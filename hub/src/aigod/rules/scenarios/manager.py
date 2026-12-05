"""Scenario scoring: objectives, awards, the end of a run and the scoreboard.

State lives in `rules.json` under the key `scenario`:

    {"scenario_id": "last_pantheon", "start_year": 1, "finished": false,
     "end_year": null, "awards": {"ignis": {"survive": {"points": 100, "year": 142}}}}

`start_year` is the first year > 0 the engine reports after the manager is built.
The run ends at `start_year + max_years`: the `at_end` objectives are evaluated once,
without an event, one `objective_progress` event per scorable objective goes out with
`final: true`, `exports/scoreboard.json` is written atomically and the game is paused.
The end is claimed in the state before any of that, so a restart never scores twice.
The hub keeps serving.

`always` objectives are achievements: the first time one holds, on any event or year
tick, it is awarded once, with its year, and never again.

Scoreboard rows hold the points an objective contributed (0 until it is awarded), so
a god's total is the sum of its rows. An objective a god cannot score (no patron
kingdom for a `$patron` id) keeps its row with `unscorable` holding the reason.

Order: points descending, then the earlier year of the god's last award, then god id.
A god with no award comes after a god with one at the same points.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from aigod.contracts.config import ObjectiveCheck, ScenarioConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event, HubEventType
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.rules.engine import RulesEngine
from aigod.rules.scenarios.load import BoundObjective, expand_objectives
from aigod.rules.state import RulesState

logger = logging.getLogger(__name__)

RULE_KEY = "scenario"
SCOREBOARD_FILE = Path("exports") / "scoreboard.json"
# A god with no award sorts after every god that has one, at the same points.
_NO_AWARD_YEAR = 1 << 30


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class ScenarioManager:
    """Scores the objectives of one scenario. Registered with the rules engine."""

    def __init__(
        self,
        *,
        engine: RulesEngine,
        state: RulesState,
        episode: Episode,
        container: ServiceContainer,
        scenario: ScenarioConfig,
    ) -> None:
        self._engine = engine
        self._state = state
        self._episode = episode
        self._container = container
        self._scenario = scenario
        self._start_year: int | None = None
        self._end_year: int | None = None
        self._finished = False
        self._awards: dict[str, dict[str, dict[str, int]]] = {}
        self._bound_cache: list[BoundObjective] | None = None
        self._bound_key: tuple[tuple[str, int | None], ...] | None = None
        self._predicate_errors: set[tuple[str, str, str]] = set()
        self._missing_gods: set[str] = set()
        self._load()

    # --- persistence --------------------------------------------------------------------

    def _load(self) -> None:
        stored = self._state.get(RULE_KEY)
        if not isinstance(stored, dict):
            return
        if stored.get("scenario_id") not in (None, self._scenario.id):
            logger.warning(
                "rules.json holds scenario %s, not %s; scoring starts fresh",
                stored.get("scenario_id"),
                self._scenario.id,
            )
            return
        start = stored.get("start_year")
        if _is_int(start) and start > 0:
            self._start_year = start
        end = stored.get("end_year")
        if _is_int(end) and end > 0:
            self._end_year = end
        self._finished = stored.get("finished") is True
        awards = stored.get("awards")
        for god_id, rows in awards.items() if isinstance(awards, dict) else ():
            if not isinstance(rows, dict):
                continue
            for objective_id, row in rows.items():
                try:
                    award = {"points": int(row["points"]), "year": int(row["year"])}
                except (KeyError, TypeError, ValueError):
                    logger.error(
                        "scenario award %s/%s in rules.json is invalid and was skipped",
                        god_id,
                        objective_id,
                    )
                    continue
                self._awards.setdefault(god_id, {})[objective_id] = award

    def _dump(self) -> dict[str, Any]:
        return {
            "scenario_id": self._scenario.id,
            "start_year": self._start_year,
            "finished": self._finished,
            "end_year": self._end_year,
            "awards": self._awards,
        }

    async def _save(self) -> None:
        self._state.set(RULE_KEY, self._dump())
        await self._state.asave(self._episode)

    async def _save_quietly(self) -> None:
        try:
            await self._save()
        except Exception:
            logger.exception("rules.json could not be saved")

    # --- engine handler -----------------------------------------------------------------

    async def on_event(self, event: Event) -> None:
        """Award `always` objectives that hold for `event`, then check for the end."""
        await self._tick(self._event_year(event), event)

    async def on_year(self, year: int) -> None:
        """Award `always` objectives, then check for the end."""
        await self._tick(year, None)

    def _event_year(self, event: Event) -> int:
        if _is_int(event.year) and event.year > 0:
            return event.year
        return self._engine.year or 0

    async def _tick(self, year: int, event: Event | None) -> None:
        if not await self._started(year):
            return
        if self._finished:
            return
        await self._award_always(year, event)
        if year >= self._last_year():
            await self._finish(year)

    async def _started(self, year: int) -> bool:
        """Record `start_year` from the first known year. False while it is unknown."""
        if self._start_year is not None:
            return True
        if year <= 0:
            return False
        self._start_year = year
        await self._save_quietly()
        logger.info("scenario %s starts in year %d", self._scenario.id, year)
        return True

    def _last_year(self) -> int:
        """The year the run ends. Only meaningful once `start_year` is known."""
        start = self._start_year
        if start is None:
            raise HubError(HubErrorCode.INTERNAL, "the scenario has no start year yet")
        return start + self._scenario.max_years

    # --- awards -------------------------------------------------------------------------

    async def _award_always(self, year: int, event: Event | None) -> None:
        for objective in self._bound():
            if objective.check is not ObjectiveCheck.always or objective.unscorable:
                continue
            if self._award_of(objective) is not None:
                continue
            try:
                matched = await self._engine.evaluate(objective.predicate, event)
            except HubError as exc:
                self._note_predicate_error(objective, exc)
                continue
            if matched:
                await self._award(objective, year)

    async def _award(self, objective: BoundObjective, year: int) -> None:
        self._awards.setdefault(objective.god_id, {})[objective.objective_id] = {
            "points": objective.points,
            "year": year,
        }
        # Save first: an award is never given twice, also after a restart.
        await self._save_quietly()
        await self._publish_progress(
            objective, achieved=True, year=year, final=False, event_year=year
        )
        logger.info(
            "scenario %s: %s achieved %s in year %d",
            self._scenario.id,
            objective.god_id,
            objective.objective_id,
            year,
        )

    def _award_of(self, objective: BoundObjective) -> dict[str, int] | None:
        return self._awards.get(objective.god_id, {}).get(objective.objective_id)

    def _note_predicate_error(self, objective: BoundObjective, exc: HubError) -> None:
        key = (objective.god_id, objective.objective_id, str(exc.code))
        level = logging.DEBUG if key in self._predicate_errors else logging.WARNING
        self._predicate_errors.add(key)
        logger.log(
            level,
            "objective %s of %s could not be checked (%s): %s",
            objective.objective_id,
            objective.god_id,
            exc.code,
            exc,
        )

    # --- the end ------------------------------------------------------------------------

    async def _finish(self, year: int) -> None:
        """Score the `at_end` objectives once, publish the final rows, write the scoreboard."""
        results: list[tuple[BoundObjective, dict[str, int] | None]] = []
        for objective in self._bound():
            if objective.unscorable:
                results.append((objective, None))
                continue
            if objective.check is ObjectiveCheck.always:
                results.append((objective, self._award_of(objective)))
                continue
            try:
                matched = await self._engine.evaluate(objective.predicate, None)
            except HubError as exc:
                self._note_predicate_error(objective, exc)
                matched = False
            if matched and self._award_of(objective) is None:
                self._awards.setdefault(objective.god_id, {})[objective.objective_id] = {
                    "points": objective.points,
                    "year": year,
                }
            results.append((objective, self._award_of(objective)))
        # Claim the end before anything leaves the hub: a restart never scores twice.
        self._finished = True
        self._end_year = year
        await self._save_quietly()
        for objective, award in results:
            if objective.unscorable:
                continue
            await self._publish_progress(
                objective,
                achieved=award is not None,
                year=None if award is None else award["year"],
                final=True,
            )
        self._write_scoreboard()
        await self._pause_game()
        logger.info(
            "scenario %s finished in year %d; stop the hub",
            self._scenario.id,
            year,
        )

    def _write_scoreboard(self) -> None:
        path = Path(self._episode.path) / SCOREBOARD_FILE
        text = json.dumps(self.scoreboard(), indent=2, ensure_ascii=False) + "\n"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + ".tmp")
            temporary.write_text(text, encoding="utf-8", newline="\n")
            os.replace(temporary, path)
        except OSError:
            logger.exception("scoreboard.json could not be written")

    async def _pause_game(self) -> None:
        if not self._container.contains("bridge_port"):
            return
        try:
            await self._container.get("bridge_port").call("pause", {})
        except Exception:
            logger.warning("the game could not be paused at the end of the scenario", exc_info=True)

    # --- reading ------------------------------------------------------------------------

    @property
    def scenario_id(self) -> str:
        """The id of the scenario this manager scores."""
        return self._scenario.id

    @property
    def finished(self) -> bool:
        """True once the run has ended."""
        return self._finished

    def years_left(self) -> int:
        """Whole years until the end of the run; 0 once it has ended."""
        if self._finished:
            return 0
        if self._start_year is None:
            return self._scenario.max_years
        year = self._engine.year
        current = self._start_year if year is None else max(year, self._start_year)
        return max(0, self._last_year() - current)

    def scoreboard(self) -> dict[str, Any]:
        """The scoreboard: `scenario_id, title, start_year, end_year, finished, gods`."""
        rows = [self._god_row(god_id) for god_id in self._scenario.gods]
        rows.sort(key=_rank_key)
        gods: list[dict[str, Any]] = []
        for rank, (row, _last) in enumerate(rows, start=1):
            row["rank"] = rank
            gods.append(row)
        return {
            "scenario_id": self._scenario.id,
            "title": self._scenario.title,
            "start_year": self._start_year,
            "end_year": self._end_year,
            "finished": self._finished,
            "gods": gods,
        }

    def view(self) -> dict[str, Any]:
        """The `objectives` tool payload."""
        return {
            "scenario_id": self._scenario.id,
            "title": self._scenario.title,
            "years_left": self.years_left(),
            "finished": self._finished,
            "scoreboard": self.scoreboard()["gods"],
        }

    def _god_row(self, god_id: str) -> tuple[dict[str, Any], int]:
        """One god's row, and the year of its last award for the tie-break."""
        objectives: list[dict[str, Any]] = []
        points = 0
        last_year: int | None = None
        for objective in self._bound():
            if objective.god_id != god_id:
                continue
            award = self._award_of(objective)
            row: dict[str, Any] = {
                "objective_id": objective.objective_id,
                "points": 0,
                "achieved": False,
            }
            if award is not None:
                row["points"] = award["points"]
                row["achieved"] = True
                row["year"] = award["year"]
                points += award["points"]
                last_year = award["year"] if last_year is None else max(last_year, award["year"])
            elif objective.unscorable:
                row["unscorable"] = objective.unscorable
            objectives.append(row)
        row = {"god_id": god_id, "points": points, "rank": 0, "objectives": objectives}
        return row, _NO_AWARD_YEAR if last_year is None else last_year

    # --- bound objectives ---------------------------------------------------------------

    def _bound(self) -> list[BoundObjective]:
        """The bound objectives, re-expanded when the patron kingdoms changed."""
        patrons = self._patrons()
        key = tuple(sorted(patrons.items()))
        if self._bound_cache is None or key != self._bound_key:
            self._bound_cache = expand_objectives(self._scenario, patrons)
            self._bound_key = key
        return self._bound_cache

    def _patrons(self) -> dict[str, int | None]:
        registry = self._container.get("god_registry")
        patrons: dict[str, int | None] = {}
        for god_id in self._scenario.gods:
            try:
                identity = registry.get(god_id)
            except HubError:
                if god_id not in self._missing_gods:
                    self._missing_gods.add(god_id)
                    logger.warning(
                        "scenario god %s is not in gods.toml; it scores nothing",
                        god_id,
                    )
                patrons[god_id] = None
                continue
            patrons[god_id] = identity.patron_kingdom_id
        return patrons

    # --- events -------------------------------------------------------------------------

    async def _publish_progress(
        self,
        objective: BoundObjective,
        *,
        achieved: bool,
        year: int | None,
        final: bool,
        event_year: int | None = None,
    ) -> None:
        """Publish one `objective_progress`. `year` is the award year, if any."""
        params: dict[str, Any] = {
            "objective_id": objective.objective_id,
            "god_id": objective.god_id,
            "points": objective.points if achieved else 0,
            "achieved": achieved,
            "final": final,
        }
        if year is not None:
            params["year"] = year
        await self._engine.publish(
            HubEventType.objective_progress.value,
            text=_progress_text(objective, achieved=achieved, final=final),
            params=params,
            caused_by=objective.god_id,
            year=event_year,
        )


def _progress_text(objective: BoundObjective, *, achieved: bool, final: bool) -> str:
    if not achieved:
        return f"{objective.god_id} did not achieve the objective {objective.objective_id}"
    if final:
        return (
            f"{objective.god_id} ends with the objective {objective.objective_id} "
            f"({objective.points} points)"
        )
    return (
        f"{objective.god_id} achieved the objective {objective.objective_id} "
        f"({objective.points} points)"
    )


def _rank_key(item: tuple[dict[str, Any], int]) -> tuple[int, int, str]:
    row, last_year = item
    return (-row["points"], last_year, row["god_id"])
