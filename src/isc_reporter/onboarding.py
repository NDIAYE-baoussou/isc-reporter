"""Onboarding, for management: the applications connected to ISC over a period, per month (or week,
quarter, year), compared with the same period before, and what ISC does for them.

Management knows applications, ISC knows sources: one for each environment of an application. The
environments other than production are named after their application with `` - <environment>`` at the
end: ``Cegid - QAL`` is the QAL environment of Cegid, and ``Cegid User`` its production (its name starts
with Cegid, and no production is named Cegid). An application is *onboarded* when its production is
connected, *in progress* while only its test environments are. A CSV file places the sources named
otherwise.

Counts are of the sources and applications that exist today, by their creation date: those created then
deleted are not seen."""

from __future__ import annotations

import calendar
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta, timezone
from functools import cached_property

from isc_reporter import dashboard, source_status
from isc_reporter.csvio import Column, read_rows, write_table
from isc_reporter.errors import UsageError
from isc_reporter.source_status import CONNECTOR, ERROR, HEALTHY, MANUAL, READ_ONLY, SERVICE_DESK, SourceData

log = logging.getLogger(__name__)

GRAINS = ("week", "month", "quarter", "year")
DEFAULT_MONTHS = 12

PRODUCTION = "Production"
#: The environment names, at the end of a source name, that mean production.
PRODUCTION_NAMES = {"prod", "prd", "production", "live"}
#: ``<application> - <environment>``: a name ending with a dash between spaces and one word.
ENVIRONMENT = re.compile(r"^(?P<application>.*\S)\s+[-–—]\s+(?P<environment>[^\s\-–—]{1,20})$")

#: How ISC manages the accounts of an application, in words for management, most automatic first.
ACCOUNTS = {CONNECTOR: "Automatic", SERVICE_DESK: "Service desk", MANUAL: "Manual",
            READ_ONLY: "Identity source"}
ACCOUNT_ORDER = (CONNECTOR, SERVICE_DESK, MANUAL, READ_ONLY)

#: What the connector of a source does, from its features: (feature, in a list, in a chart).
CAPABILITIES = (
    ("PROVISIONING", "account creation and changes", "Creates and changes accounts"),
    ("ENABLE", "enable / disable", "Enables and disables accounts"),
    ("PASSWORD", "passwords", "Sets passwords"),
    ("UNLOCK", "unlock", "Unlocks accounts"),
    ("GROUP_PROVISIONING", "group creation", "Creates groups"),
)
AUTHENTICATION = "Sign-in to ISC with its accounts"
MODE_WORDS = {SERVICE_DESK: "Changes become tickets in {desk}.",
              MANUAL: "Changes become tasks for its owner, done by hand.",
              READ_ONLY: "Identities come from it."}

OK, FAILING, NOT_CHECKED = "OK", "Connection error", "Not checked"

APPLICATION_COLUMNS = ["Application", "In production since", "Environments", "Accounts", "What ISC does",
                       "Users can request it", "Access profiles", "Status", "Owner", "Names in ISC",
                       "In the Request Center as"]
#: The columns given by the applications of ISC (the Request Center), left out when they are not read.
REQUEST_COLUMNS = ("Users can request it", "Access profiles", "In the Request Center as")
PROGRESS_COLUMNS = ["Application", "Connected since", "Environments", "Status", "Owner", "Names in ISC"]
ENVIRONMENT_COLUMNS = ["Application", "Environment", "Name in ISC", "Connected", "Accounts", "What ISC does",
                       "Status", "Connector", "Connection", "Owner", "Cluster", "Features", "Description",
                       "Id"]
INDICATOR_COLUMNS = ["Indicator", "This period", "Previous period", "Change"]

#: The CSV file placing sources in applications and environments: the first columns of the environments.
MAPPING_SCHEMA = {"Name in ISC": Column(("source", "source name", "name", "nom", "nom dans isc")),
                  "Application": Column(("app", "application name")),
                  "Environment": Column(("env", "environnement"))}


# -- the period ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Period:
    start: date            # the first day
    end: date              # the last day, included

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def __contains__(self, day: object) -> bool:
        return isinstance(day, date) and self.start <= day <= self.end

    def text(self) -> str:
        return f"{self.start:%Y-%m-%d} to {self.end:%Y-%m-%d}"


def _months_back(day: date, months: int) -> date:
    """*day*, *months* months earlier (the last day of the month when that month is shorter)."""
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def periods(months: int | None = None, since: date | None = None, until: date | None = None,
            today: date | None = None) -> tuple[Period, Period]:
    """The period of the report and the one it is compared with. By default the last *months* months
    (12), this one included, up to *until* (today), compared with the same days *months* months earlier;
    with *since*, from that day, compared with as many days just before."""
    end = until or today or date.today()
    if since is not None:
        if since > end:
            raise UsageError(f"--since {since} is after the end of the period ({end})")
        current = Period(since, end)
        last = since - timedelta(days=1)
        return current, Period(last - timedelta(days=current.days - 1), last)
    months = DEFAULT_MONTHS if months is None else months
    if months < 1:
        raise UsageError("--months must be 1 or more")
    start = _months_back(end.replace(day=1), months - 1)
    return Period(start, end), Period(_months_back(start, months), _months_back(end, months))


def bucket(day: date, by: str) -> str:
    """The week (2026-W05), month (2026-01), quarter (2026-Q1) or year (2026) of *day*."""
    if by == "week":
        year, week, _ = day.isocalendar()
        return f"{year}-W{week:02d}"
    if by == "quarter":
        return f"{day.year}-Q{(day.month - 1) // 3 + 1}"
    if by == "year":
        return str(day.year)
    return f"{day:%Y-%m}"


def buckets(period: Period, by: str) -> list[tuple[str, date]]:
    """``(label, its last day in the period)`` of each week, month, quarter or year of *period*, in order,
    those without anything created included."""
    found: dict[str, date] = {}
    day = period.start
    while day <= period.end:
        found[bucket(day, by)] = day
        day += timedelta(days=1)
    return list(found.items())


def created(obj: dict) -> date | None:
    """The day (UTC) a source or an application was created."""
    moment = source_status.when(obj.get("created"))
    return moment.astimezone(timezone.utc).date() if moment else None


# -- applications and their environments --------------------------------------------------------


def _key(text: str) -> str:
    return " ".join(str(text).casefold().split())


def environment_name(text: str) -> str:
    """An environment as written, Production for none or for PROD, PRD, Production or Live."""
    text = " ".join(str(text).split())
    return PRODUCTION if not text or text.casefold() in PRODUCTION_NAMES else text


def split_name(name: str) -> tuple[str, str]:
    """The application and the environment a source name gives: Cegid and QAL for ``Cegid - QAL``; a name
    without `` - <environment>`` at the end is the production of the application of that name."""
    name = " ".join(str(name).split())
    found = ENVIRONMENT.match(name)
    if not found:
        return name, PRODUCTION
    return found["application"], environment_name(found["environment"])


def read_mapping(path: str | None) -> dict[str, tuple[str, str]]:
    """The application and the environment of the sources listed in the CSV file *path* (columns *Name in
    ISC*, *Application* and *Environment*, the first ones of the environments CSV), by name in lower case.
    An empty cell keeps what the name says."""
    if not path:
        return {}
    found = read_rows(path, MAPPING_SCHEMA)
    if "Name in ISC" not in found.columns:
        raise UsageError(f"{path} has no 'Name in ISC' (or 'Source') column")
    return {_key(row["Name in ISC"]): (row.get("Application", ""), row.get("Environment", ""))
            for row in found.rows if row.get("Name in ISC")}


def _first(sources: list[dict]) -> date | None:
    days = [day for day in map(created, sources) if day]
    return min(days) if days else None


@dataclass
class Application:
    """A business application: its environments (their sources in ISC) and its entries in the Request
    Center (the applications of ISC on the accounts of its sources)."""

    name: str
    environments: dict[str, list[dict]] = field(default_factory=dict)
    entries: list[dict] = field(default_factory=list)

    def ordered(self) -> list[str]:
        """Its environments, production first."""
        return sorted(self.environments, key=lambda env: (env != PRODUCTION, env.casefold()))

    @property
    def sources(self) -> list[dict]:
        return [source for env in self.ordered() for source in self.environments[env]]

    @property
    def production(self) -> list[dict]:
        return self.environments.get(PRODUCTION, [])

    @cached_property
    def live(self) -> date | None:
        """The day its production was connected: its first production source created."""
        return _first(self.production)

    @cached_property
    def first(self) -> date | None:
        """The day its first environment was connected."""
        return _first(self.sources)

    def in_production(self, day: date) -> bool:
        return self.live is not None and self.live <= day

    def in_progress(self, day: date) -> bool:
        """Only test environments connected on *day*."""
        return self.first is not None and self.first <= day and not self.in_production(day)


def group(sources: list[dict], entries: list[dict] | None = None,
          mapping: dict[str, tuple[str, str]] | None = None) -> list[Application]:
    """The applications of *sources*, with their entries in the Request Center (*entries*, the applications
    of ISC, by the source of their accounts).

    The environment of a source is at the end of its name (`` - QAL``), the rest naming its application. A
    production source joins the application of the test environments whose name starts its own, when no
    production has exactly that name: Cegid User is the production of Cegid, with Cegid - QAL. *mapping*
    (:func:`read_mapping`) places the sources named otherwise."""
    mapping = mapping or {}
    parsed = []
    for source in sources:
        name = str(source.get("name") or source.get("id") or "")
        application, environment = split_name(name)
        given = mapping.get(_key(name))
        if given:
            application = " ".join(given[0].split()) or application
            environment = environment_name(given[1]) if given[1].strip() else environment
        parsed.append((source, application, environment, bool(given)))
    tested: dict[str, str] = {}
    for _, application, environment, _ in parsed:
        if environment != PRODUCTION:
            tested.setdefault(_key(application), application)
    produced = {_key(application) for _, application, environment, _ in parsed if environment == PRODUCTION}
    joinable = [key for key in tested if key not in produced]

    found: dict[str, Application] = {}
    for source, application, environment, given in parsed:
        key = _key(application)
        if environment == PRODUCTION and not given and key not in tested:
            starts = [test for test in joinable if key.startswith(test + " ")]
            if starts:
                key = max(starts, key=len)
                application = tested[key]
        app = found.setdefault(key, Application(application))
        same = {env.casefold(): env for env in app.environments}
        app.environments.setdefault(same.get(environment.casefold(), environment), []).append(source)

    holder = {str(source.get("id")): app for app in found.values() for source in app.sources
              if source.get("id")}
    for entry in entries or []:
        app = holder.get(str((entry.get("accountSource") or {}).get("id") or ""))
        if app is not None:
            app.entries.append(entry)
    return sorted(found.values(), key=lambda app: app.name.casefold())


# -- reading -----------------------------------------------------------------------------------


@dataclass
class OnboardingData:
    sources: SourceData                      # all the sources, with clusters and service desks
    apps: list[dict] | None                  # the applications of ISC (Request Center); None: not read
    period: Period
    previous: Period
    by: str = "month"
    notes: list[str] = field(default_factory=list)


def fetch(isc, period: Period, previous: Period, by: str = "month", access_profiles: bool = True
          ) -> OnboardingData:
    """The sources (their list, the clusters and the service desk integrations: a few calls), the
    applications of ISC, and the access profiles of those created in *period* or on a source created in
    *period* (one call each), unless not *access_profiles*. Applications that cannot be read are noted,
    and the report goes on without them."""
    from isc_reporter import applications
    from isc_reporter.api import error_message

    sources = source_status.fetch(isc, quick=True)
    notes = list(sources.notes)
    try:
        apps = applications.fetch(isc)
    except Exception as exc:
        apps = None
        notes.append(f"The Request Center was not read ({error_message(exc)}): whether users can request "
                     "the applications is not given.")
    else:
        log.info("%d application(s) of the Request Center read", len(apps))
        connected = {str(s.get("id")) for s in sources.sources if created(s) in period}
        new = [app for app in apps if created(app) in period
               or str((app.get("accountSource") or {}).get("id") or "") in connected]
        if new and access_profiles:
            log.info("Reading the access profiles of %d application(s)", len(new))
            notes += applications.add_access_profiles(isc, new)
    return OnboardingData(sources, apps, period, previous, by, notes)


# -- analysis ----------------------------------------------------------------------------------


def _features(source: dict) -> set[str]:
    return {str(feature).upper() for feature in source.get("features") or []}


def mode(source: dict, desks: dict[str, str]) -> str:
    """How ISC changes the accounts of *source* (source_status.PROVISIONING)."""
    return source_status.provisioning(source, desks.get(source.get("id", ""), ""))


def main_source(app: Application, desks: dict[str, str]) -> dict:
    """The source that tells how ISC manages the accounts of *app*: of its production (of its test
    environments while it has none), the most automatic, then the first connected."""
    return min(app.production or app.sources,
               key=lambda s: (ACCOUNT_ORDER.index(mode(s, desks)), created(s) or date.max, s.get("name", "")))


def capabilities(source: dict, how: str) -> list[str]:
    """What ISC does with the source, as chart labels: what its connector does to accounts (when ISC
    manages them through it, *how*), and sign-in to ISC. Whether users can request access is told by the
    Request Center, not by the features of the source."""
    features = _features(source)
    found = [label for feature, _, label in CAPABILITIES if feature in features] if how == CONNECTOR else []
    if "AUTHENTICATE" in features:
        found.append(AUTHENTICATION)
    return found


def capability_text(source: dict, how: str, desk: str = "") -> str:
    """What ISC does with the accounts of the source, in a sentence or two."""
    features = _features(source)
    if how == CONNECTOR:
        words = ", ".join(words for feature, words, _ in CAPABILITIES if feature in features)
        text = f"{words[:1].upper()}{words[1:]}."
    else:
        text = MODE_WORDS.get(how, "").format(desk=desk)
    extra = f" {AUTHENTICATION}." if AUTHENTICATION in capabilities(source, how) else ""
    return f"{text}{extra}".strip()


def status(sources: list[dict]) -> str:
    """Connection error when a source fails its health check, OK when they all pass it."""
    healths = {source_status.health(source)[0] for source in sources}
    if ERROR in healths:
        return FAILING
    return OK if healths == {HEALTHY} else NOT_CHECKED


def _yes(value) -> str:
    return "yes" if value else "no"


def _day(day: date | None) -> str:
    return f"{day:%Y-%m-%d}" if day else ""


def _requestable(app: Application) -> bool:
    return any(entry.get("enabled", True) and entry.get("appCenterEnabled") for entry in app.entries)


def application_row(app: Application, data: OnboardingData) -> dict:
    """*app* in words: APPLICATION_COLUMNS and PROGRESS_COLUMNS (without REQUEST_COLUMNS when the Request
    Center is not read)."""
    desks = data.sources.service_desks
    main = main_source(app, desks)
    how = mode(main, desks)
    row = {"Application": app.name, "In production since": _day(app.live), "Connected since": _day(app.first),
           "Environments": ", ".join(app.ordered()), "Accounts": ACCOUNTS[how],
           "What ISC does": capability_text(main, how, desks.get(main.get("id", ""), "")),
           "Status": status(app.production or app.sources),
           "Owner": (main.get("owner") or {}).get("name", ""),
           "Names in ISC": ", ".join(str(source.get("name", "")) for source in app.sources)}
    if data.apps is not None:
        counts = [entry.get("accessProfileCount") for entry in app.entries]
        names = sorted((str(entry.get("name", "")) for entry in app.entries), key=str.casefold)
        row.update({"Users can request it": _yes(_requestable(app)),
                    "Access profiles": "" if None in counts else sum(counts),
                    "In the Request Center as": ", ".join(names)})
    return row


def environment_row(app: Application, environment: str, source: dict, data: OnboardingData) -> dict:
    desks = data.sources.service_desks
    how = mode(source, desks)
    order = {feature: index for index, feature in enumerate(source_status.FEATURES)}
    features = sorted((str(f) for f in source.get("features") or []), key=lambda f: (order.get(f, 99), f))
    return {"Application": app.name, "Environment": environment, "Name in ISC": source.get("name", ""),
            "Connected": _day(created(source)), "Accounts": ACCOUNTS[how],
            "What ISC does": capability_text(source, how, desks.get(source.get("id", ""), "")),
            "Status": status([source]),
            "Connector": source.get("connectorName") or source.get("connector") or source.get("type") or "",
            "Connection": str(source.get("connectionType") or "").capitalize(),
            "Owner": (source.get("owner") or {}).get("name", ""),
            "Cluster": (source.get("cluster") or {}).get("name", ""), "Features": ", ".join(features),
            "Description": source.get("description") or "", "Id": source.get("id", "")}


ONBOARDED = "Applications onboarded (production connected)"
AUTOMATIC = "Onboarded with automatic account management"
REQUESTABLE = "Onboarded that users can request"
CONNECTED = "Environments connected"
PRODUCTIONS = "Production environments connected"
TESTS = "Test environments connected"
LIVE = "Applications in production at the end of the period"
PROGRESS = "Applications in progress at the end of the period (test only)"


@dataclass
class Result:
    data: OnboardingData
    applications: list[Application]        # all of them
    onboarded: list[Application]           # their production connected in the period
    in_progress: list[Application]         # only test environments at the end of the period
    rows: list[dict]                       # the onboarded ones, APPLICATION_COLUMNS
    progress: list[dict]                   # the ones in progress, PROGRESS_COLUMNS
    environments: list[dict]               # the environments connected in the period, ENVIRONMENT_COLUMNS
    before: dict[str, int | None]          # the figures of the previous period
    indicators: list[dict]                 # INDICATOR_COLUMNS
    per_period: list[dict]
    mapped: int = 0                        # sources placed by the mapping file
    undated: int = 0                       # sources without a creation date



def application_columns(data: OnboardingData) -> list[str]:
    """The columns of the onboarded applications: without the Request Center when it is not read."""
    return [c for c in APPLICATION_COLUMNS if data.apps is not None or c not in REQUEST_COLUMNS]


def _figures(applications: list[Application], period: Period, data: OnboardingData) -> dict[str, int | None]:
    """The figures of a period."""
    desks = data.sources.service_desks
    onboarded = [app for app in applications if app.live in period]
    connected = [env for app in applications for env, found in app.environments.items()
                 for source in found if created(source) in period]
    production = connected.count(PRODUCTION)
    return {ONBOARDED: len(onboarded),
            AUTOMATIC: sum(mode(main_source(app, desks), desks) == CONNECTOR for app in onboarded),
            REQUESTABLE: sum(map(_requestable, onboarded)) if data.apps is not None else None,
            CONNECTED: len(connected), PRODUCTIONS: production, TESTS: len(connected) - production,
            LIVE: sum(app.in_production(period.end) for app in applications),
            PROGRESS: sum(app.in_progress(period.end) for app in applications)}


def analyse(data: OnboardingData, mapping: dict[str, tuple[str, str]] | None = None) -> Result:
    """The figures of *data*; *mapping* (:func:`read_mapping`) places the sources not named after their
    application and environment."""
    mapping = mapping or {}
    applications = group(data.sources.sources, data.apps, mapping)
    period, by = data.period, data.by
    now, before = _figures(applications, period, data), _figures(applications, data.previous, data)
    indicators = []
    for name, value in now.items():
        if value is None:
            continue
        change = value - (before[name] or 0)
        indicators.append({"Indicator": name, "This period": value, "Previous period": before[name],
                           "Change": f"{change:+d}" if change else "0"})

    onboarded = sorted((app for app in applications if app.live in period),
                       key=lambda app: (app.live, app.name.casefold()))
    waiting = sorted((app for app in applications if app.in_progress(period.end)),
                     key=lambda app: (app.first, app.name.casefold()))
    columns = application_columns(data)
    rows = [{c: row[c] for c in columns} for row in (application_row(app, data) for app in onboarded)]
    progress = [{c: row[c] for c in PROGRESS_COLUMNS}
                for row in (application_row(app, data) for app in waiting)]
    environments = sorted((environment_row(app, env, source, data) for app in applications
                           for env in app.ordered() for source in app.environments[env]
                           if created(source) in period),
                          key=lambda row: (row["Connected"], row["Application"].casefold(),
                                           row["Environment"] != PRODUCTION, row["Environment"]))

    live = Counter(bucket(app.live, by) for app in onboarded)
    connected = Counter(bucket(day, by) for day in (created(source) for app in applications
                                                    for source in app.sources) if day in period)
    per_period = [{"Period": label, "Applications onboarded": live[label],
                   "Environments connected": connected[label],
                   "In production at the end": sum(app.in_production(last) for app in applications),
                   "In progress at the end": sum(app.in_progress(last) for app in applications)}
                  for label, last in buckets(period, by)]
    mapped = sum(_key(source.get("name") or source.get("id") or "") in mapping
                 for source in data.sources.sources)
    undated = sum(created(source) is None for source in data.sources.sources)
    return Result(data, applications, onboarded, waiting, rows, progress, environments, before, indicators,
                  per_period, mapped, undated)


# -- the report --------------------------------------------------------------------------------


COLOURS = {ACCOUNTS[CONNECTOR]: dashboard.GREEN, ACCOUNTS[SERVICE_DESK]: dashboard.BLUE,
           ACCOUNTS[MANUAL]: dashboard.AMBER, ACCOUNTS[READ_ONLY]: "546E7A"}
PROGRESS_COLOUR = "8E24AA"


def _versus(value: int, before: int | None) -> str:
    if before is None:
        return ""
    change = value - before
    return f"  ({change:+d} vs the period before)" if change else "  (as many as the period before)"


def _kpis(result: Result) -> list[tuple[str, str, str]]:
    figures = {row["Indicator"]: row["This period"] for row in result.indicators}
    count = len(result.onboarded)
    kpis = [("Applications onboarded", f"{count}{_versus(count, result.before[ONBOARDED])}", dashboard.BLUE),
            ("Applications in production", f"{figures[LIVE]}  ({count} new)", dashboard.BLUE),
            ("In progress (test environments only)", str(figures[PROGRESS]), PROGRESS_COLOUR),
            ("Environments connected",
             f"{figures[CONNECTED]}  ({figures[PRODUCTIONS]} production, {figures[TESTS]} test)",
             dashboard.BLUE)]
    if count:
        automatic = figures[AUTOMATIC]
        kpis.append(("Automatic account management",
                     f"{automatic} of {count} onboarded  ({automatic / count:.0%})",
                     dashboard.GREEN if automatic == count else dashboard.BLUE))
        if REQUESTABLE in figures:
            shown = figures[REQUESTABLE]
            kpis.append(("Users can request them", f"{shown} of {count} onboarded",
                         dashboard.GREEN if shown == count else dashboard.BLUE))
        failing = sum(row["Status"] == FAILING for row in result.rows)
        kpis.append(("Connection errors", f"{failing} of {count} onboarded",
                     dashboard.RED if failing else dashboard.GREEN))
    return kpis


def _charts(result: Result) -> list[dashboard.Chart]:
    by = result.data.by
    labels = [row["Period"] for row in result.per_period]
    charts = [dashboard.Chart(f"Applications onboarded per {by}", "bar", labels,
                              [("Applications onboarded", [row["Applications onboarded"]
                                                           for row in result.per_period], dashboard.BLUE)])]
    desks = result.data.sources.service_desks
    mains = [(source, mode(source, desks))
             for source in (main_source(app, desks) for app in result.onboarded)]
    hows = Counter(ACCOUNTS[how] for _, how in mains)
    present = [ACCOUNTS[how] for how in ACCOUNT_ORDER if hows[ACCOUNTS[how]]]
    if present:
        charts.append(dashboard.Chart("How their accounts are managed", "doughnut", present,
                                      [("Applications", [hows[label] for label in present], "")]))
    able = Counter(label for source, how in mains for label in capabilities(source, how))
    order = [label for _, _, label in CAPABILITIES] + [AUTHENTICATION]
    found = [label for label in order if able[label]]
    if found:
        charts.append(dashboard.Chart("What ISC does for them", "bar", found,
                                      [("Applications", [able[label] for label in found], dashboard.GREEN)]))
    environments = Counter(row["Environment"] for row in result.environments)
    names = sorted(environments, key=lambda env: (env != PRODUCTION, -environments[env], env.casefold()))
    if names:
        charts.append(dashboard.Chart("Environments connected", "bar", names,
                                      [("Environments", [environments[env] for env in names],
                                        dashboard.BLUE)]))
    return charts


def read_me(result: Result) -> list[tuple[str, str]]:
    data, by = result.data, result.data.by
    lines = [
        ("Purpose", "For management: the applications connected to ISC over the period, compared with the "
                    "same period before, and what ISC does for them."),
        ("Period", f"{data.period.text()}, compared with {data.previous.text()}; per {by}."),
        ("Applications", "ISC connects to each environment of an application (production, QAL, DEV...) "
                         "through a source. A source named '<application> - <environment>' (Cegid - QAL) is "
                         "that environment of the application, a source without ' - <environment>' at the "
                         "end (or with PROD, PRD) its production. A production source whose name starts "
                         "with the name of test environments joins them when no production has exactly that "
                         "name: Cegid User is the production of Cegid, with Cegid - QAL. 'Names in ISC' "
                         "gives the sources of each application. To place the sources named otherwise, "
                         "give --mapping a CSV file with the columns Name in ISC, Application and "
                         "Environment (the first ones of the environments CSV)."
                         + (f" {result.mapped} source(s) placed by the mapping file."
                            if result.mapped else "")),
        ("Onboarded", "An application is onboarded when its production is connected (the day of its first "
                      "production source), in progress while only its test environments are."),
        ("Accounts", "How ISC manages the accounts of the application, from its production: Automatic (by "
                     "its connector), Service desk (tickets), Manual (tasks for its owner, done by hand), or "
                     "Identity source (where identities come from, such as HR)."),
        ("What ISC does", "What its connector does (account creation and changes, enable / disable, "
                          "passwords, unlock, group creation) and sign-in to ISC with its accounts, from the "
                          "features of the source ('Features', as ISC names them, in Environments "
                          "connected)."),
        ("Status", "Connection error when a production source fails its health check, OK when they all "
                   "pass it, Not checked otherwise."),
        ("Dashboard", "Key figures and charts."),
        ("Indicators", "Each figure for the period and for the one before, and the change. 'At the end of "
                       "the period': on its last day."),
        (f"Per {by}", f"The applications onboarded and the environments connected each {by}, and the "
                      f"applications in production and in progress at its end."),
        ("Applications onboarded", "Their production connected in the period: since when, their "
                                   "environments, how ISC manages their accounts and what it does, whether "
                                   "users can request them in the Request Center and how many access "
                                   "profiles they can ask for, their status and owner."),
        ("Applications in progress", "Only their test environments connected at the end of the period."),
        ("Environments connected", "Each source created in the period, with its application and "
                                   "environment, connector, features and owner."),
        ("Counted", "The sources that exist today, by their creation date: those created then deleted are "
                    "not seen." + (f" {result.undated} without a creation date are left out of the periods."
                                   if result.undated else "")),
    ]
    if data.apps is None:
        lines.append(("Request Center", "Not read: whether users can request the applications is not "
                                        "given."))
    lines += [("Note", note) for note in data.notes]
    return lines


def build_dashboard(result: Result, title: str = "") -> dashboard.Dashboard:
    per = f"Per {result.data.by}"
    colours = {"Status": {OK: "green", FAILING: "red", NOT_CHECKED: "grey"}}
    tables = [
        dashboard.Table("Indicators", result.indicators, wide={"Indicator"}),
        dashboard.Table(per, result.per_period),
        dashboard.Table("Applications onboarded", result.rows,
                        wide={"What ISC does", "Names in ISC", "In the Request Center as"},
                        text_colours=colours),
        dashboard.Table("Applications in progress", result.progress, wide={"Names in ISC"},
                        text_colours=colours),
        dashboard.Table("Environments connected", result.environments,
                        wide={"What ISC does", "Features", "Description"}, text_colours=colours),
    ]
    request = ["Users can request it"] if result.data.apps is not None else []
    sections = [
        dashboard.Section("Indicators", result.indicators, INDICATOR_COLUMNS),
        dashboard.Section(per, result.per_period, list(result.per_period[0]) if result.per_period else []),
        dashboard.Section("Applications onboarded", result.rows,
                          ["Application", "In production since", "Environments", "Accounts", "What ISC does",
                           *request, "Status"]),
        dashboard.Section("Applications in progress", result.progress,
                          ["Application", "Connected since", "Environments", "Owner"]),
        dashboard.Section("Environments connected", result.environments,
                          ["Application", "Environment", "Name in ISC", "Connected", "Accounts", "Status"]),
    ]
    subtitle = dashboard.subtitle(result.data.sources.origin, result.data.period.text())
    return dashboard.Dashboard(
        title or "Application onboarding", subtitle, _kpis(result), _charts(result), tables, sections,
        read_me(result), colours=COLOURS, wide_pdf={"What ISC does", "Indicator"},
        alert=lambda row: row.get("Status") == FAILING)


def write_xlsx(path: str, result: Result, title: str = "") -> str:
    return dashboard.write_xlsx(build_dashboard(result, title), path)


def write_pdf(path: str, result: Result, title: str = "", max_rows: int = 500) -> str:
    return dashboard.write_pdf(build_dashboard(result, title), path, max_rows)


def write_csv(base: str, result: Result) -> list[str]:
    """``<base>.csv`` (per week, month...), ``<base>-applications.csv`` (onboarded),
    ``<base>-in-progress.csv`` and ``<base>-environments.csv`` (connected in the period)."""
    written = []
    if result.per_period:
        columns = list(result.per_period[0])
        written.append(write_table(base + ".csv", columns,
                                   [[row[c] for c in columns] for row in result.per_period], ";"))
    for suffix, columns, rows in (("-applications", application_columns(result.data), result.rows),
                                  ("-in-progress", PROGRESS_COLUMNS, result.progress),
                                  ("-environments", ENVIRONMENT_COLUMNS, result.environments)):
        written.append(write_table(base + suffix + ".csv", columns, [[r[c] for c in columns] for r in rows],
                                   ";"))
    return written
