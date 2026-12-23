"""The test defaults stack and its resolver.

Every setting of a test but its title, description, Dev Revision and Bench is resolved
through four layers, per setting: the instance's defaults for the test type, then the
Engine's defaults for the test type, then the chosen Preset, then the author's
Overrides. A layer that leaves a setting out passes the lower value through. Test-wide
settings resolve against Dev's Engine; per-side settings against each side's own
Engine, and a Preset's per-side value applies to both sides. An SPSA test's Tuned
configuration plays both sides, so its per-side settings resolve once,
against its Engine's Dev defaults, at paths without a side (`threads`).

The rules of each setting live here, in `SETTINGS` and the layer shapes, so a new
setting extends the resolver in one place. The resolver itself is pure: its callers
load the layers, pin the Revisions and handle Bench.
"""

import enum
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from functools import cache
from typing import Annotated, Literal, TypedDict, get_type_hints

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
    with_config,
)

from plyforge import spsa
from plyforge.models import BookState, NetworkState, ScaleMethod, Side, TestType
from plyforge.problems import ValidationIssue
from plyforge.stats import EloModel  # noqa: TC001  # Pydantic reads the TypedDicts' annotations at runtime
from plyforge.time_control import checked_time_control
from plyforge_protocol import (
    RESERVED_OPTION_NAMES,
    DrawAdjudication,  # Pydantic reads the TypedDicts' annotations at runtime
    ResignAdjudication,  # Pydantic reads the TypedDicts' annotations at runtime
    SyzygyPieces,  # Pydantic reads the TypedDicts' annotations at runtime
)
from plyforge_protocol.time_control import TIME_CONTROL
from plyforge_protocol.uci_options import ExtraOptions, option_key, parse_options

# A time control: a fastchess clock `[moves/]seconds[+increment]`, such as `10+0.1`, or
# `MT=<ms>`, `N=<nodes>` or `D=<depth>` (`plyforge_protocol.time_control`).
TimeControl = Annotated[
    str,
    Field(max_length=64, pattern=TIME_CONTROL.pattern),
    AfterValidator(checked_time_control),
]
ProfileName = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[\w.-]+$")]
# Games are played in pairs.
Games = Annotated[int, Field(ge=2, le=1_000_000, multiple_of=2)]
# The threads one engine searches with in each game.
Threads = Annotated[int, Field(ge=1, le=1024)]
# The transposition table each engine allocates per game, in MB.
Hash = Annotated[int, Field(ge=1, le=65_536)]
Priority = Annotated[int, Field(ge=-1000, le=1000)]
# Relative: a test with throughput 200 gets twice the threads of one with 100.
Throughput = Annotated[int, Field(ge=1, le=10_000)]
# A file in the instance's store, by its SHA-256.
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
# A Book, by the SHA-256 of its plain text.
BookHash = Sha256
# A Network of a side's Engine, by the SHA-256 of its file.
NetworkHash = Sha256
# Elo bounds beyond this are no test anyone would run, and the LLR maths can't place
# such extreme hypotheses in every model.
ELO_BOUND_LIMIT = 200
EloBound = Annotated[float, Field(ge=-ELO_BOUND_LIMIT, le=ELO_BOUND_LIMIT)]
# Error rates and bound gaps below these give infinite Wald bounds, or hypotheses the
# LLR maths can't tell apart.
ErrorRate = Annotated[float, Field(ge=0.001, lt=0.5)]
MIN_BOUND_GAP = 0.01


# SPSA. `spsa.Schedule.derive` holds the rules of a schedule, so each value is checked
# by deriving the schedule it would give with the other settings at their defaults, and
# `resolved_issues` derives the schedule of the settings together, since some only fail
# together: gamma = 200 is fine over one Iteration but beyond a float over a hundred.


def _schedule_check[T: (int, float)](settings: Callable[[T], spsa.Settings]) -> AfterValidator:
    """Checks a value by deriving the schedule of no parameters that `settings` gives."""

    def check(value: T) -> T:
        spsa.Schedule.derive([], settings(value))
        return value

    return AfterValidator(check)


# The run length of an SPSA test, in Iterations: one Iteration is one game pair, so at
# most as many pairs as a test's games allow.
MAX_ITERATIONS = 500_000
Iterations = Annotated[
    int, Field(le=MAX_ITERATIONS), _schedule_check(lambda n: spsa.Settings(iterations=n))
]
SpsaAlpha = Annotated[float, _schedule_check(lambda x: spsa.Settings(iterations=1, alpha=x))]
SpsaGamma = Annotated[float, _schedule_check(lambda x: spsa.Settings(iterations=1, gamma=x))]
ARatio = Annotated[float, _schedule_check(lambda x: spsa.Settings(iterations=1, a_ratio=x))]
PairsPerPerturbation = Annotated[int, Field(ge=1, le=10_000)]
MAX_PARAMETERS = 256


def _not_reserved_option(name: str) -> str:
    if name.lower() in RESERVED_OPTION_NAMES:
        msg = f"{name} is an option the worker sets itself"
        raise ValueError(msg)
    return name


# A tuned parameter's UCI option name, which the worker passes to fastchess as
# `option.<name>=<value>`: no spaces or `=`, no commas, which separate a parameter's
# fields as the form edits them, and not an option the worker sets.
ParameterName = Annotated[
    str,
    Field(min_length=1, max_length=100, pattern=r"^[^\s=,]+$"),
    AfterValidator(_not_reserved_option),
]


@with_config(ConfigDict(extra="forbid"))
class SpsaParameter(TypedDict):
    """One tuned engine option: whole start and bounds for an integer one."""

    name: ParameterName
    kind: spsa.ParameterKind
    start: float
    min: float
    max: float
    c_end: float
    r_end: float


def spsa_parameter(parameter: SpsaParameter) -> spsa.Parameter:
    return spsa.Parameter(
        parameter["name"],
        parameter["kind"],
        start=parameter["start"],
        minimum=parameter["min"],
        maximum=parameter["max"],
        c_end=parameter["c_end"],
        r_end=parameter["r_end"],
    )


def _checked_parameter(parameter: SpsaParameter) -> SpsaParameter:
    spsa.Schedule.derive([spsa_parameter(parameter)], spsa.Settings(iterations=1))
    return parameter


def _distinct_names(parameters: list[SpsaParameter]) -> list[SpsaParameter]:
    seen: set[str] = set()
    for parameter in parameters:
        name = parameter["name"]
        if name.lower() in seen:
            msg = f"{name} is tuned twice; UCI option names ignore case"
            raise ValueError(msg)
        seen.add(name.lower())
    return parameters


SpsaParameters = Annotated[
    list[Annotated[SpsaParameter, AfterValidator(_checked_parameter)]],
    Field(min_length=1, max_length=MAX_PARAMETERS),
    AfterValidator(_distinct_names),
]


# The layers. Each is sparse: a setting left out passes the lower layer's value
# through. A null is a value, where a setting allows one: `games: null` is "no
# maximum", which lifts a lower layer's maximum for an SPRT test, and `syzygy: null`
# needs no tables.


@with_config(ConfigDict(extra="forbid"))
class SideSettings(TypedDict, total=False):
    """Settings each side of a test has its own value of."""

    # A Build profile of the side's Engine, by name; its default one if no layer names one.
    profile: ProfileName
    # A Network of the side's Engine, by hash; null for none. Its default one, or none,
    # if no layer names one. Never in an Engine's defaults, which have its default.
    network: NetworkHash | None
    threads: Threads
    hash: Hash
    options: ExtraOptions


@with_config(ConfigDict(extra="forbid"))
class TestWideSettings(TypedDict, total=False):
    """Settings of the test as a whole. The SPRT ones apply only to SPRT tests, the
    SPSA ones only to SPSA tests."""

    # The time control at Reference NPS: a clock, movetime, nodes or depth.
    tc: TimeControl
    # Every game a Fixed-games test plays, or the most an SPRT test may play; null for
    # no maximum, which only an SPRT test may have. An SPSA test runs for `iterations`.
    games: Games | None
    elo0: EloBound
    elo1: EloBound
    elo_model: EloModel
    alpha: ErrorRate
    beta: ErrorRate
    scale_method: ScaleMethod
    # The pieces of Syzygy tables a worker needs; null for none.
    syzygy: SyzygyPieces | None
    # Resignation and evaluation-based draw adjudication; null when disabled.
    resign: ResignAdjudication | None
    draw: DrawAdjudication | None
    # The Book the games open from; null plays every game from the start position.
    book: BookHash | None
    # Whether workers upload the games they play, for download from the test's page.
    save_pgns: bool
    priority: Priority
    throughput: Throughput
    # An SPSA test's run length, in Iterations (game pairs).
    iterations: Iterations
    # The SPSA schedule's exponents for the gain (alpha) and the magnitude (gamma), and A as a
    # fraction of the Iterations.
    spsa_alpha: SpsaAlpha
    spsa_gamma: SpsaGamma
    a_ratio: ARatio
    # The pairs each Perturbation covers; null for the automatic size.
    pairs_per_perturbation: PairsPerPerturbation | None
    # The engine options an SPSA test tunes. Never an instance default: they belong to
    # an Engine.
    parameters: SpsaParameters


@with_config(ConfigDict(extra="forbid"))
class InstanceDefaults(TestWideSettings, total=False):
    """The instance's defaults for one test type, at the bottom of the stack. They give
    every setting of the type; per-side defaults apply to both sides."""

    threads: Threads
    hash: Hash


@with_config(ConfigDict(extra="forbid"))
class SidedSettings(TestWideSettings, total=False):
    """An Engine's defaults for one test type, or a test's Overrides: test-wide
    settings, and each side's own. An Engine's `dev` values apply when it plays Dev,
    its `base` values when it plays Base, and its test-wide ones when it plays Dev."""

    dev: SideSettings
    base: SideSettings


@with_config(ConfigDict(extra="forbid"))
class PresetSettings(TestWideSettings, SideSettings, total=False):
    """A Preset's settings. Its per-side values apply to both sides."""


@with_config(ConfigDict(extra="forbid"))
class DraftOverrides(SidedSettings, SideSettings, total=False):
    """A test draft's Overrides: test-wide settings, and per-side ones as the type plays
    them. A Fixed-games or SPRT test gives each side's under `dev` and `base`; an SPSA
    test, whose one configuration plays both sides, gives them without a side, as a
    Preset does."""


INSTANCE_DEFAULTS = TypeAdapter(InstanceDefaults)
SIDED_SETTINGS = TypeAdapter(SidedSettings)
DRAFT_OVERRIDES = TypeAdapter(DraftOverrides)
PRESET_SETTINGS = TypeAdapter(PresetSettings)

# The priority a test or Datagen run gets unless an approver gives another.
DEFAULT_PRIORITY = 0
# The throughput a Datagen run gets likewise. A test's comes from the defaults.
DEFAULT_THROUGHPUT = 100

# The approvers' settings. Clones take them from instance defaults unless the author
# overrides them.
type SchedulingSetting = Literal["priority", "throughput"]
SCHEDULING_SETTINGS: tuple[SchedulingSetting, ...] = ("priority", "throughput")


class Scope(enum.StrEnum):
    TEST = "test"
    SIDE = "side"


ALL_TYPES = frozenset(TestType)
# The types that play a number of games, rather than of Iterations.
GAMES_TYPES = frozenset({TestType.FIXED_GAMES, TestType.SPRT})
SPRT_ONLY = frozenset({TestType.SPRT})
SPSA_ONLY = frozenset({TestType.SPSA})
TYPE_LABELS = {TestType.FIXED_GAMES: "Fixed-games", TestType.SPRT: "SPRT", TestType.SPSA: "SPSA"}


@dataclass(frozen=True)
class Setting:
    name: str
    scope: Scope
    # The test types it applies to.
    types: frozenset[TestType]
    # Its name in messages.
    label: str
    # Whether the instance's defaults give it. A Build profile and a Network belong to
    # an Engine.
    in_instance: bool = True


# Every setting the stack resolves, in the order a test's settings list them.
SETTINGS = (
    Setting("tc", Scope.TEST, ALL_TYPES, "Time control"),
    Setting("games", Scope.TEST, GAMES_TYPES, "Games"),
    Setting("elo0", Scope.TEST, SPRT_ONLY, "Elo0"),
    Setting("elo1", Scope.TEST, SPRT_ONLY, "Elo1"),
    Setting("elo_model", Scope.TEST, SPRT_ONLY, "Elo model"),
    Setting("alpha", Scope.TEST, SPRT_ONLY, "Alpha"),
    Setting("beta", Scope.TEST, SPRT_ONLY, "Beta"),
    Setting("iterations", Scope.TEST, SPSA_ONLY, "Iterations"),
    Setting("spsa_alpha", Scope.TEST, SPSA_ONLY, "SPSA alpha"),
    Setting("spsa_gamma", Scope.TEST, SPSA_ONLY, "SPSA gamma"),
    Setting("a_ratio", Scope.TEST, SPSA_ONLY, "A-ratio"),
    Setting("pairs_per_perturbation", Scope.TEST, SPSA_ONLY, "Pairs per Perturbation"),
    Setting("parameters", Scope.TEST, SPSA_ONLY, "Parameters", in_instance=False),
    Setting("scale_method", Scope.TEST, ALL_TYPES, "Scale method"),
    Setting("syzygy", Scope.TEST, ALL_TYPES, "Syzygy tables"),
    Setting("resign", Scope.TEST, ALL_TYPES, "Resign adjudication"),
    Setting("draw", Scope.TEST, ALL_TYPES, "Draw adjudication"),
    Setting("book", Scope.TEST, ALL_TYPES, "Book"),
    Setting("save_pgns", Scope.TEST, ALL_TYPES, "Save PGNs"),
    Setting("priority", Scope.TEST, ALL_TYPES, "Priority"),
    Setting("throughput", Scope.TEST, ALL_TYPES, "Throughput"),
    Setting("profile", Scope.SIDE, ALL_TYPES, "Build profile", in_instance=False),
    Setting("network", Scope.SIDE, ALL_TYPES, "Network", in_instance=False),
    Setting("threads", Scope.SIDE, ALL_TYPES, "Threads"),
    Setting("hash", Scope.SIDE, ALL_TYPES, "Hash"),
    Setting("options", Scope.SIDE, ALL_TYPES, "Extra UCI options", in_instance=False),
)
SETTINGS_BY_NAME = {setting.name: setting for setting in SETTINGS}
SIDE_SETTING_NAMES = tuple(setting.name for setting in SETTINGS if setting.scope == Scope.SIDE)
# The types whose Tuned configuration plays both sides.
SHARED_TYPES = SPSA_ONLY
SIDES = (Side.DEV, Side.BASE)


def _setting_paths() -> list[str]:
    """Every path the API keys a setting by: a test-wide setting's name, a per-side one's
    at each side (`dev.threads`) and without a side for an SPSA test's one configuration
    (`threads`), and Base's Revision, which resolves with the settings."""
    paths: list[str] = []
    for setting in SETTINGS:
        if setting.scope == Scope.SIDE:
            paths += [setting.name, *(f"{side.value}.{setting.name}" for side in SIDES)]
        else:
            paths.append(setting.name)
    return [*paths, "base.ref"]


# A setting by its path, so the API's schema lists them. Built from `SETTINGS`, so a new
# setting adds its paths.
SettingPath = enum.StrEnum("SettingPath", {path: path for path in _setting_paths()})
# A setting of a cloned test by path, or its Reference NPS, which a clone compares too.
ClonedPath = enum.StrEnum("ClonedPath", {path: path for path in [*SettingPath, "reference_nps"]})


def resign_rule(stored: dict[str, JsonValue] | None) -> ResignAdjudication | None:
    """Rebuild a test's saved resignation adjudication rule from JSONB, or None if disabled."""
    return None if stored is None else ResignAdjudication.model_validate(stored)


def draw_rule(stored: dict[str, JsonValue] | None) -> DrawAdjudication | None:
    """Rebuild a test's saved draw adjudication rule from JSONB, or None if disabled."""
    return None if stored is None else DrawAdjudication.model_validate(stored)


def applicable(test_type: TestType) -> list[Setting]:
    return [setting for setting in SETTINGS if test_type in setting.types]


@cache
def _adapter(name: str) -> TypeAdapter[object]:
    """Checks one setting's value, as the layer shapes do."""
    hints = {
        **get_type_hints(TestWideSettings, include_extras=True),
        **get_type_hints(SideSettings, include_extras=True),
    }
    return TypeAdapter(hints[name])


def _only_for(setting: Setting) -> str:
    types = " and ".join(TYPE_LABELS[t] for t in TestType if t in setting.types)
    return f"{setting.label} applies only to {types} tests."


class Source(enum.StrEnum):
    """The layer a setting's value came from."""

    INSTANCE = "instance"
    ENGINE = "engine"
    PRESET = "preset"
    OVERRIDE = "override"
    # Changed on the live test after creation, as priority and throughput may be.
    EDITED = "edited"


# A layer as stored. The resolver checks each value it gives, so one stored before a
# limit changed is reported where it applies rather than refused when loaded.
type RawLayer = Mapping[str, JsonValue]


@dataclass(frozen=True)
class BookRef:
    """A Book a layer names, as the resolver needs it."""

    name: str
    state: BookState


@dataclass(frozen=True)
class NetworkRef:
    """A Network of a side's Engine, as the resolver needs it."""

    name: str
    state: NetworkState


@dataclass(frozen=True)
class EngineLayer:
    """One side's Engine, as the resolver needs it."""

    name: str
    # Its defaults for the test type, a `SidedSettings`.
    defaults: RawLayer
    profiles: frozenset[str]
    # Its profiles that set no network make variable, for engines that bundle or
    # download their own network: a side building with one plays with no Network.
    networkless_profiles: frozenset[str]
    default_profile: str
    # Its Networks by hash, deleted ones too, and its default one's hash, if it has one.
    networks: Mapping[str, NetworkRef]
    default_network: str | None


@dataclass(frozen=True)
class PresetLayer:
    name: str
    # A `PresetSettings`.
    settings: RawLayer


@dataclass(frozen=True)
class DefaultLayers:
    """The defaults a draft resolves against: those of its type, of each side's Engine
    and of its Preset, if it chose one, and the Books they name, by hash."""

    # An `InstanceDefaults`.
    instance: RawLayer
    dev: EngineLayer
    base: EngineLayer
    preset: PresetLayer | None
    books: Mapping[str, BookRef]

    def engine(self, side: Side) -> EngineLayer:
        return self.dev if side == Side.DEV else self.base


@dataclass(frozen=True)
class StackEntry:
    source: Source
    # The instance, the Engine's name, the Preset's name or the test.
    label: str
    value: JsonValue
    # False for a Preset's Build profile or Network that the side's Engine doesn't
    # have, which that side passes over, and for every Network of a side whose Build
    # profile sets no network make variable.
    applied: bool = True


@dataclass(frozen=True)
class Resolved:
    value: JsonValue
    source: Source
    # Every layer that gave a value, lowest first; the last one applied wins.
    stack: tuple[StackEntry, ...]


@dataclass(frozen=True)
class Resolution:
    # By path: a test-wide setting's name, or `dev.threads` for a side's.
    settings: dict[str, Resolved]
    # Any invalid value, located at `settings` and the setting's path.
    errors: list[ValidationIssue]
    # What resolved otherwise than the layers say, without stopping the test: a
    # Preset's Build profile or Network that a side's Engine doesn't have.
    notices: list[ValidationIssue]


@dataclass(frozen=True)
class _Slot:
    """Where a test's per-side settings resolve: each side's own, or for a type in
    `SHARED_TYPES` its one configuration, against its Engine's Dev defaults."""

    side: Side
    shared: bool = False

    def path(self, name: str) -> str:
        return name if self.shared else f"{self.side.value}.{name}"

    @property
    def name(self) -> str | None:
        """The side by name in messages; None for a shared configuration."""
        return None if self.shared else self.side.value.title()

    def owned(self, thing: str) -> str:
        """`thing` of the slot in messages: `Dev's Engine`, or `The Engine`."""
        return f"The {thing}" if self.name is None else f"{self.name}'s {thing}"


def _slots(test_type: TestType) -> tuple[_Slot, ...]:
    if test_type in SHARED_TYPES:
        return (_Slot(Side.DEV, shared=True),)
    return tuple(_Slot(side) for side in SIDES)


def _issue(loc: tuple[str | int, ...], msg: str, type_: str) -> ValidationIssue:
    return ValidationIssue(loc=list(loc), msg=msg, type=type_)


def _value_issues(
    name: str, value: JsonValue, loc: tuple[str | int, ...], prefix: str = ""
) -> list[ValidationIssue]:
    try:
        _adapter(name).validate_python(value)
    except ValidationError as error:
        return [_issue((*loc, *e["loc"]), f"{prefix}{e['msg']}", e["type"]) for e in error.errors()]
    return []


def _side_values(layer: RawLayer, side: Side) -> RawLayer:
    values = layer.get(side.value)
    return values if isinstance(values, dict) else {}


def _test_values(layer: RawLayer) -> RawLayer:
    return {
        key: value
        for key, value in layer.items()
        if key not in SIDES and key not in SIDE_SETTING_NAMES
    }


def _shared_values(layer: RawLayer) -> RawLayer:
    """A layer's per-side values given without a side, as a Preset or an SPSA draft's
    Overrides give them."""
    return {key: value for key, value in layer.items() if key in SIDE_SETTING_NAMES}


def _layers(
    slot: _Slot | None, overrides: RawLayer, loaded: DefaultLayers
) -> list[tuple[Source, str, RawLayer]]:
    """The layers that may give a setting of `slot`, or a test-wide one, lowest first."""
    if slot is None:
        engine = loaded.dev
        engine_values = _test_values(engine.defaults)
        override_values = _test_values(overrides)
    else:
        engine = loaded.engine(slot.side)
        engine_values = {
            "options": "",
            "profile": engine.default_profile,
            **_side_values(engine.defaults, slot.side),
            # Its default Network, chosen among its Networks, never in its defaults.
            "network": engine.default_network,
        }
        override_values = (
            _shared_values(overrides) if slot.shared else _side_values(overrides, slot.side)
        )
    layers: list[tuple[Source, str, RawLayer]] = [
        (Source.INSTANCE, "Instance", loaded.instance),
        (Source.ENGINE, engine.name, engine_values),
    ]
    if loaded.preset is not None:
        layers.append((Source.PRESET, loaded.preset.name, loaded.preset.settings))
    layers.append((Source.OVERRIDE, "Override", override_values))
    return layers


def _skipped(
    entry: StackEntry, setting: Setting, engine: EngineLayer, slot: _Slot
) -> tuple[str, str] | None:
    """Why a side passes over the entry's value, and the notice's type, or None if it
    takes it. A Build profile
    and a Network belong to one Engine, and a Preset's per-side values apply to both
    sides, so a Preset's applies only to the sides whose Engine has it. A Preset's null
    Network, for none, applies to both."""
    if entry.source != Source.PRESET:
        return None
    engine_name = f"{slot.owned('Engine')} {engine.name}"
    to = "" if slot.name is None else f" to {slot.name}"
    if setting.name == "profile" and entry.value not in engine.profiles:
        return (
            f"{engine_name} has no Build profile called {entry.value}, "
            f"so {entry.label}'s doesn't apply{to}.",
            "preset_profile_skipped",
        )
    if (
        setting.name == "network"
        and isinstance(entry.value, str)
        and entry.value not in engine.networks
    ):
        return (
            f"{engine_name} has no Network {entry.value[:12]}, "
            f"so {entry.label}'s doesn't apply{to}.",
            "preset_network_skipped",
        )
    return None


def resolve(
    test_type: TestType,
    overrides: DraftOverrides,
    loaded: DefaultLayers,
    *,
    use_instance_scheduling: bool = False,
) -> Resolution:
    """Resolve each setting that applies to `test_type` through the stack, then check
    the values each layer gave and the resolved settings together. Every problem is
    reported at once: a check of settings together is left out only where a setting it
    needs is itself invalid."""
    settings: dict[str, Resolved] = {}
    errors: list[ValidationIssue] = []
    notices: list[ValidationIssue] = []
    invalid: set[str] = set()
    given: RawLayer = DRAFT_OVERRIDES.dump_python(overrides, mode="json")
    slots = _slots(test_type)
    for setting in applicable(test_type):
        instance_scheduling = use_instance_scheduling and setting.name in SCHEDULING_SETTINGS
        targets: tuple[_Slot | None, ...] = slots if setting.scope == Scope.SIDE else (None,)
        for slot in targets:
            path = setting.name if slot is None else slot.path(setting.name)
            loc: tuple[str | int, ...] = ("settings", *path.split("."))
            stack = [
                StackEntry(source, label, values[setting.name])
                for source, label, values in _layers(slot, given, loaded)
                if setting.name in values
                and (not instance_scheduling or source in (Source.INSTANCE, Source.OVERRIDE))
            ]
            if slot is not None:
                engine = loaded.engine(slot.side)
                for index, entry in enumerate(stack):
                    if (skipped := _skipped(entry, setting, engine, slot)) is not None:
                        stack[index] = StackEntry(entry.source, entry.label, entry.value, False)
                        notices.append(_issue(loc, *skipped))
            applied = [entry for entry in stack if entry.applied]
            if (
                setting.name == "network"
                and slot is not None
                and (unused := _network_unused(slot, stack, applied, settings, loaded)) is not None
            ):
                settings[path], notice = unused
                notices += notice
                continue
            if not applied:
                errors.append(_issue(loc, f"No default gives the {setting.label}.", "missing"))
                invalid.add(path)
                continue
            found = [
                issue
                for entry in applied
                for issue in _value_issues(setting.name, entry.value, loc, f"{entry.label}: ")
            ]
            winner = applied[-1]
            if setting.name == "profile" and slot is not None:
                engine = loaded.engine(slot.side)
                if winner.value not in engine.profiles:
                    found.append(
                        _issue(
                            loc,
                            f"{slot.owned('Engine')} {engine.name} has no Build "
                            f"profile called {winner.value} ({winner.label}).",
                            "profile_not_found",
                        )
                    )
            if setting.name == "book" and not found:
                found += book_issues(winner.value, loaded.books, loc, f"{winner.label}: ")
            if setting.name == "network" and slot is not None and not found:
                engine = loaded.engine(slot.side)
                found += network_issues(
                    winner.value, engine.networks, engine.name, loc, f"{winner.label}: "
                )
            if found:
                errors += found
                invalid.add(path)
            settings[path] = Resolved(winner.value, winner.source, tuple(stack))
    values = {path: resolved.value for path, resolved in settings.items()}
    errors += resolved_issues(test_type, values, ("settings",), skip=invalid)
    return Resolution(settings, errors, notices)


def _network_unused(
    slot: _Slot,
    stack: list[StackEntry],
    applied: list[StackEntry],
    settings: Mapping[str, Resolved],
    loaded: DefaultLayers,
) -> tuple[Resolved, list[ValidationIssue]] | None:
    """No Network, from the side's Build profile, if that profile sets no network make
    variable, with a notice if the `applied` entries of its stack would have given one;
    None if it sets one."""
    profile = settings.get(slot.path("profile"))
    if profile is None or profile.value not in loaded.engine(slot.side).networkless_profiles:
        return None
    passed_over = tuple(StackEntry(e.source, e.label, e.value, False) for e in stack)
    notices = []
    if applied and applied[-1].value is not None:
        builds = "the test builds" if slot.name is None else f"{slot.name} builds"
        notices.append(
            _issue(
                ("settings", *slot.path("network").split(".")),
                f"{slot.owned('Build profile')} {profile.value} sets no network make "
                f"variable, so {builds} without a Network.",
                "network_unused",
            )
        )
    return Resolved(None, profile.source, passed_over), notices


def draft_shape_issues(test_type: TestType, overrides: DraftOverrides) -> list[ValidationIssue]:
    """Per-side Overrides given otherwise than the type plays them: an SPSA test's
    without a side, every other type's under `dev` or `base`."""
    at = ("body", "overrides")
    if test_type in SHARED_TYPES:
        return [
            _issue(
                (*at, side.value),
                "An SPSA test's one configuration plays both sides: give its per-side "
                "settings without dev or base.",
                "not_applicable",
            )
            for side in SIDES
            if side.value in overrides
        ]
    return [
        _issue(
            (*at, name),
            f"{SETTINGS_BY_NAME[name].label} is per side: give it under dev or base.",
            "not_applicable",
        )
        for name in SIDE_SETTING_NAMES
        if name in overrides
    ]


def sided(test_type: TestType, overrides: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    """A draft's Overrides with each side's values under `dev` and `base`, as a test
    keeps them: an SPSA test's one configuration's for both sides."""
    if test_type not in SHARED_TYPES:
        return dict(overrides)
    values = _shared_values(overrides)
    sides: dict[str, JsonValue] = {side.value: dict(values) for side in SIDES} if values else {}
    return {**_test_values(overrides), **sides}


def shared(overrides: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    """A test's kept Overrides as an SPSA draft gives them: Dev's per-side values,
    which its one configuration played on both sides, without a side."""
    return {**_test_values(overrides), **_side_values(overrides, Side.DEV)}


def sided_paths[T](test_type: TestType, values: Mapping[str, T]) -> dict[str, T]:
    """Values by path with each per-side one at `dev.` and `base.` paths, as a test keeps
    them: an SPSA test's one configuration's at both."""
    if test_type not in SHARED_TYPES:
        return dict(values)
    paths: dict[str, T] = {}
    for path, value in values.items():
        if path in SIDE_SETTING_NAMES:
            paths.update({f"{side.value}.{path}": value for side in SIDES})
        else:
            paths[path] = value
    return paths


def stored_overrides(
    test_type: TestType, overrides: DraftOverrides, resolution: Resolution
) -> dict[str, JsonValue]:
    """The Overrides as a test keeps them for its clones, each side's under `dev` and
    `base`: without a side's Network that its Build profile left unused, so a clone
    never brings back a Network the test didn't play with."""
    stored: dict[str, JsonValue] = DRAFT_OVERRIDES.dump_python(overrides, mode="json")
    for slot in _slots(test_type):
        resolved = resolution.settings.get(slot.path("network"))
        if resolved is None or not any(
            e.source == Source.OVERRIDE and not e.applied for e in resolved.stack
        ):
            continue
        if slot.shared:
            stored.pop("network", None)
            continue
        values = stored.get(slot.side.value)
        if isinstance(values, dict):
            kept = {name: value for name, value in values.items() if name != "network"}
            if kept:
                stored[slot.side.value] = kept
            else:
                del stored[slot.side.value]
    return sided(test_type, stored)


def books_named(*layers: RawLayer) -> set[str]:
    """The hashes of the Books some layers name. Only test-wide values name one."""
    return {value for layer in layers if isinstance(value := layer.get("book"), str)}


def book_issues(
    value: JsonValue, books: Mapping[str, BookRef], loc: tuple[str | int, ...], prefix: str = ""
) -> list[ValidationIssue]:
    """What is wrong with a test's Book: one not on the instance, deleted, or whose file
    went missing, which no worker could play from. Null, for no Book, is always fine."""
    if not isinstance(value, str):
        return []
    book = books.get(value)
    if book is None:
        return [_issue(loc, f"{prefix}There is no Book {value[:12]}.", "book_not_found")]
    match book.state:
        case BookState.LIVE:
            return []
        case BookState.DELETED:
            msg = f"The Book {book.name} was deleted. Choose another Book."
            return [_issue(loc, prefix + msg, "book_deleted")]
        case BookState.MISSING:
            msg = (
                f"The Book {book.name} has no file on the instance. "
                "Add it again to restore it, or choose another Book."
            )
            return [_issue(loc, prefix + msg, "book_missing")]


def network_issues(
    value: JsonValue,
    networks: Mapping[str, NetworkRef],
    engine: str,
    loc: tuple[str | int, ...],
    prefix: str = "",
) -> list[ValidationIssue]:
    """What is wrong with a side's Network: one its Engine (`engine`, by name) doesn't
    have, deleted, or whose file went missing, which no worker could build with. Null,
    for no Network, is always fine."""
    if not isinstance(value, str):
        return []
    network = networks.get(value)
    if network is None:
        msg = f"{engine} has no Network {value[:12]}."
        return [_issue(loc, prefix + msg, "network_not_found")]
    match network.state:
        case NetworkState.LIVE:
            return []
        case NetworkState.DELETED:
            msg = f"The Network {network.name} was deleted. Choose another Network."
            return [_issue(loc, prefix + msg, "network_deleted")]
        case NetworkState.MISSING:
            msg = (
                f"The Network {network.name} has no file on the instance. "
                "Upload it again to restore it, or choose another Network."
            )
            return [_issue(loc, prefix + msg, "network_missing")]


def resolved_issues(
    test_type: TestType,
    values: Mapping[str, JsonValue],
    at: tuple[str | int, ...],
    skip: Collection[str] = (),
) -> list[ValidationIssue]:
    """What is wrong with resolved settings taken together, leaving out the checks that
    need a setting in `skip`, one already reported as invalid or missing."""
    issues: list[ValidationIssue] = []
    if test_type == TestType.FIXED_GAMES and "games" not in skip and values.get("games") is None:
        issues.append(
            _issue((*at, "games"), "A Fixed-games test needs a number of games.", "value_error")
        )
    if test_type == TestType.SPRT and not {"elo0", "elo1"} & set(skip):
        elo0, elo1 = values.get("elo0"), values.get("elo1")
        if (
            isinstance(elo0, int | float)
            and isinstance(elo1, int | float)
            and elo1 - elo0 < MIN_BOUND_GAP
        ):
            issues.append(
                _issue(
                    (*at, "elo1"),
                    f"Elo1 must be at least {MIN_BOUND_GAP} greater than Elo0.",
                    "value_error",
                )
            )
    if test_type == TestType.SPSA:
        issues += _schedule_issues(values, at, skip)
        if "parameters" in values and "parameters" not in skip:
            names = {
                p["name"].lower() for p in _PARAMETER_LIST.validate_python(values["parameters"])
            }
            for slot in _slots(test_type):
                path = slot.path("options")
                text = values.get(path)
                if path in skip or not isinstance(text, str):
                    continue
                clashes = [name for name in parse_options(text) if option_key(name) in names]
                if clashes:
                    issues.append(
                        _issue(
                            (*at, *path.split(".")),
                            f"Fixed options clash with a tuned parameter: {', '.join(clashes)}. "
                            "Remove them from extra UCI options.",
                            "value_error",
                        )
                    )
    return issues


_PARAMETER_LIST = TypeAdapter(SpsaParameters)
_COUNT = TypeAdapter(int)
_NUMBER = TypeAdapter(float)


def _schedule_issues(
    values: Mapping[str, JsonValue], at: tuple[str | int, ...], skip: Collection[str]
) -> list[ValidationIssue]:
    """Whether the SPSA settings give a schedule together, each problem at the setting
    that causes it: an exponent too large for the Iterations, then a parameter whose
    gains a float can't hold. A check needing a setting in `skip`, or one not given, as
    the parameters aren't in the instance's defaults, is left out."""

    def given(*names: str) -> bool:
        return all(name in values and name not in skip for name in names)

    if not given("iterations", "spsa_alpha", "spsa_gamma", "a_ratio"):
        return []
    settings = spsa.Settings(
        iterations=_COUNT.validate_python(values["iterations"]),
        alpha=_NUMBER.validate_python(values["spsa_alpha"]),
        gamma=_NUMBER.validate_python(values["spsa_gamma"]),
        a_ratio=_NUMBER.validate_python(values["a_ratio"]),
    )
    exponents = (
        ("spsa_gamma", replace(settings, alpha=0, a_ratio=0)),
        ("spsa_alpha", replace(settings, gamma=0)),
    )
    issues = [
        _issue((*at, name), message, "value_error")
        for name, alone in exponents
        if (message := _underivable([], alone)) is not None
    ]
    if issues or not given("parameters"):
        return issues
    parameters = _PARAMETER_LIST.validate_python(values["parameters"])
    return [
        _issue((*at, "parameters", index), message, "value_error")
        for index, parameter in enumerate(parameters)
        if (message := _underivable([spsa_parameter(parameter)], settings)) is not None
    ]


def _underivable(parameters: list[spsa.Parameter], settings: spsa.Settings) -> str | None:
    """Why `spsa.Schedule.derive` finds no schedule, or None if it finds one."""
    try:
        spsa.Schedule.derive(parameters, settings)
    except ValueError as error:
        return str(error)
    return None


def _not_applicable(
    test_type: TestType, keys: object, at: tuple[str | int, ...]
) -> list[ValidationIssue]:
    if not isinstance(keys, Mapping):
        return []
    return [
        _issue((*at, key), _only_for(SETTINGS_BY_NAME[key]), "not_applicable")
        for key in keys
        if key in SETTINGS_BY_NAME and test_type not in SETTINGS_BY_NAME[key].types
    ]


def instance_issues(test_type: TestType, defaults: InstanceDefaults) -> list[ValidationIssue]:
    """What is wrong with instance defaults for `test_type`: they must give every
    setting of the type and nothing else, and make a valid test on their own."""
    at = ("body",)
    missing = [
        setting.name
        for setting in applicable(test_type)
        if setting.in_instance and setting.name not in defaults
    ]
    issues = [_issue((*at, name), "Field required", "missing") for name in missing]
    issues += _not_applicable(test_type, defaults, at)
    issues += [
        _issue(
            (*at, key),
            f"{SETTINGS_BY_NAME[key].label} can't be an instance default.",
            "not_applicable",
        )
        for key in defaults
        if key in SETTINGS_BY_NAME
        and not SETTINGS_BY_NAME[key].in_instance
        and test_type in SETTINGS_BY_NAME[key].types
    ]
    values = INSTANCE_DEFAULTS.dump_python(defaults, mode="json")
    return issues + resolved_issues(test_type, values, at, skip=missing)


def engine_issues(
    test_type: TestType, defaults: SidedSettings, profiles: frozenset[str]
) -> list[ValidationIssue]:
    """What is wrong with an Engine's defaults for `test_type`: settings of other
    types, Build profiles it doesn't have, and a Network, which its default Network
    gives."""
    at = ("body",)
    issues = _not_applicable(test_type, defaults, at)
    if test_type in SHARED_TYPES and Side.BASE in defaults:
        issues.append(
            _issue(
                (*at, Side.BASE.value),
                "An SPSA test's one configuration plays both sides, from the Engine's "
                "Dev defaults: give them under dev.",
                "not_applicable",
            )
        )
    for side in SIDES:
        values = defaults.get(side, {})
        profile = values.get("profile")
        if profile is not None and profile not in profiles:
            issues.append(_profile_missing((*at, side.value, "profile"), profile))
        if "network" in values:
            issues.append(
                _issue(
                    (*at, side.value, "network"),
                    "An Engine's defaults can't name a Network: choose its default Network.",
                    "not_applicable",
                )
            )
    return issues


def preset_issues(
    settings: PresetSettings, profiles: frozenset[str], at: tuple[str | int, ...]
) -> list[ValidationIssue]:
    """What is wrong with a Preset's settings: a Build profile its Engine doesn't have."""
    profile = settings.get("profile")
    if profile is not None and profile not in profiles:
        return [_profile_missing((*at, "profile"), profile)]
    return []


def _profile_missing(loc: tuple[str | int, ...], name: str) -> ValidationIssue:
    return _issue(loc, f"There is no Build profile called {name}.", "profile_not_found")


def preset_from_overrides(overrides: SidedSettings, networks: Collection[str]) -> PresetSettings:
    """A test's Overrides as a Preset of Dev's Engine, which has the Networks with the
    hashes `networks`: its test-wide values and one value of each per-side setting, for
    both sides. A Preset can't hold separate Dev and Base values, so where both sides
    give one, Dev's is kept; where only Base gives one, Base's is, but for a Network
    Dev's Engine doesn't have, which belongs to Base's."""
    given: RawLayer = SIDED_SETTINGS.dump_python(overrides, mode="json")
    base = dict(_side_values(given, Side.BASE))
    if isinstance(network := base.get("network"), str) and network not in networks:
        del base["network"]
    return PRESET_SETTINGS.validate_python(
        {**_test_values(given), **base, **_side_values(given, Side.DEV)}
    )


def _profile_paths(layer: RawLayer, name: str) -> list[str]:
    """Where an Engine's defaults or a Preset name the Build profile `name`: `profile`
    in a Preset, `dev.profile` or `base.profile` in an Engine's defaults."""
    paths = ["profile"] if layer.get("profile") == name else []
    return paths + [
        f"{side.value}.profile"
        for side in SIDES
        if _side_values(layer, side).get("profile") == name
    ]


def names_profile(layer: RawLayer, name: str) -> bool:
    """Whether an Engine's defaults or a Preset name the Build profile `name`."""
    return bool(_profile_paths(layer, name))


def with_profile_renamed(layer: RawLayer, old: str, new: str) -> dict[str, JsonValue]:
    """An Engine's defaults or a Preset with the Build profile `old` called `new`."""
    renamed = dict(layer)
    for path in _profile_paths(layer, old):
        side, _, _ = path.rpartition(".")
        if side:
            renamed[side] = {**_side_values(layer, Side(side)), "profile": new}
        else:
            renamed["profile"] = new
    return renamed


def flat(settings: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    """A layer's values by path: `dev.threads` for a side's."""
    paths: dict[str, JsonValue] = {}
    for key, value in settings.items():
        if key in SIDES and isinstance(value, Mapping):
            paths.update({f"{key}.{name}": side_value for name, side_value in value.items()})
        else:
            paths[key] = value
    return paths


def layer_changes(
    before: Mapping[str, JsonValue], after: Mapping[str, JsonValue]
) -> dict[str, JsonValue]:
    """What changed between two layers, by path, for the audit log; a setting left out
    is null."""
    old, new = flat(before), flat(after)
    return {
        path: {"from": old.get(path), "to": new.get(path)}
        for path in dict.fromkeys([*old, *new])
        if old.get(path) != new.get(path) or (path in old) != (path in new)
    }
