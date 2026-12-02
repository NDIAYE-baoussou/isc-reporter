"""The onboarding report: the sources and applications created over a period, for management."""

import csv
from datetime import date, datetime, timezone

import pytest

from conftest import FakeApi, FakeIsc, Raw
from isc_reporter import cli, demo, onboarding
from isc_reporter.errors import UsageError

NOW = datetime(2026, 10, 15, 12, tzinfo=timezone.utc)


def analysed(apps=True):
    sources, listed = demo.sample_onboarding(NOW)
    current, previous = onboarding.periods(today=NOW.date())
    return onboarding.analyse(onboarding.OnboardingData(sources, listed if apps else None, current, previous))


def test_periods():
    current, previous = onboarding.periods(today=date(2026, 10, 15))            # the last 12 months
    assert (current.text(), previous.text()) == ("2025-11-01 to 2026-10-15", "2024-11-01 to 2025-10-15")
    current, previous = onboarding.periods(1, until=date(2026, 3, 31))
    assert (current.text(), previous.text()) == ("2026-03-01 to 2026-03-31", "2026-02-01 to 2026-02-28")
    current, previous = onboarding.periods(since=date(2026, 7, 1), until=date(2026, 9, 30))
    assert previous.text() == "2026-03-31 to 2026-06-30"                          # as many days before
    assert date(2026, 7, 1) in current and date(2026, 6, 30) not in current and None not in current
    with pytest.raises(UsageError):
        onboarding.periods(0)
    with pytest.raises(UsageError):
        onboarding.periods(since=date(2026, 5, 1), until=date(2026, 4, 1))


def test_buckets():
    period = onboarding.Period(date(2025, 12, 29), date(2026, 1, 5))
    assert onboarding.buckets(period, "week") == [("2026-W01", date(2026, 1, 4)), ("2026-W02",
                                                                                   date(2026, 1, 5))]
    assert [label for label, _ in onboarding.buckets(period, "month")] == ["2025-12", "2026-01"]
    assert [label for label, _ in onboarding.buckets(period, "quarter")] == ["2025-Q4", "2026-Q1"]
    assert [label for label, _ in onboarding.buckets(period, "year")] == ["2025", "2026"]
    assert onboarding.created({"created": "2026-01-05T23:30:00-02:00"}) == date(2026, 1, 6)     # in UTC
    assert onboarding.created({}) is None


def test_figures_and_what_the_new_sources_do():
    result = analysed()
    figures = {r["Indicator"]: (r["This period"], r["Previous period"],
                                r["Change"]) for r in result.indicators}
    assert figures["Sources created"] == (13, 4, "+9")
    assert figures["Applications created"] == (8, 4, "+4")
    assert figures["New sources provisioned by their connector"] == (8, 2, "+6")
    assert figures["New applications in the Request Center"] == (6, 4, "+2")
    assert figures["Sources at the end of the period"] == (17, 4, "+13")
    assert len(result.per_period) == 12                                         # months without any included
    assert result.per_period[-1] == {"Period": "2026-10", "Sources created": 1, "Applications created": 0,
                                     "Sources in total": 17, "Applications in total": 12}
    assert result.per_period[5]["Sources created"] == 0                          # 2026-04
    rows = {row["Source"]: row for row in result.sources}
    assert rows["Okta"]["Capabilities"] == (
        "Automatic, by its connector: account creation and changes, enable / disable, passwords, unlock, "
        "group creation. Pass-through authentication.")
    assert rows["Jira"]["Capabilities"].endswith("enable / disable. Accounts can be requested.")
    assert rows["Door Access"]["Capabilities"] == "Service desk: changes become tickets in ServiceNow."
    assert rows["Payroll Export"]["Capabilities"] == "Manual: changes become work items for its owner."
    assert rows["Workday"]["Capabilities"] == "Read only: identities come from it (authoritative)."
    assert rows["GitHub"]["Health"] == "Error"
    apps = {row["Application"]: row for row in result.apps}
    assert (apps["Expenses"]["In the Request Center"], apps["Microsoft 365"]["Access profiles"]) == ("no", 5)

    kpis = {label: value for label, value, _ in onboarding._kpis(result)}
    assert kpis["Sources created"] == "13  (+9 vs the period before)"
    assert kpis["Applications created"] == "8  (+4 vs the period before)"
    assert kpis["New sources provisioned automatically"] == "8 of 13  (62%)"
    assert kpis["New sources in error"] == "1 of 13"
    charts = {chart.title: chart for chart in onboarding._charts(result)}
    assert [name for name, _, _ in charts["Created per month"].series] == ["Sources", "Applications"]
    able = charts["What the new sources can do"]
    assert dict(zip(able.categories, able.series[0][1], strict=True))["Creates and changes accounts"] == 8


def test_without_the_applications():
    result = analysed(apps=False)
    assert not any("Applications" in row["Indicator"] for row in result.indicators)
    assert list(result.per_period[0]) == ["Period", "Sources created", "Sources in total"]
    board = onboarding.build_dashboard(result)
    assert [table.name for table in board.tables] == ["Indicators", "Per month", "New sources"]
    assert ("Applications", "Not read: only the sources are counted.") in board.read_me


def tenant(apps_status=200):
    sources, apps = demo.sample_onboarding(NOW)
    plain = [{k: v for k, v in app.items() if k not in ("accessProfiles",
                                                        "accessProfileCount")} for app in apps]

    def listed(limit=None, offset=0, **kwargs):
        if apps_status != 200:
            raise type("ApiException", (Exception,), {"status": apps_status})("forbidden")
        return Raw([] if offset else plain)

    def profiles(id, limit=None, offset=0, **kwargs):
        return Raw([] if offset else [{"id": f"{id}-profile", "name": "Users"}])

    return FakeIsc(
        sources=FakeApi(list_sources_v1_without_preload_content=Raw(sources.sources)),
        managed_clusters=FakeApi(get_managed_clusters_v1_without_preload_content=Raw([])),
        service_desk_integrations=FakeApi(get_service_desk_integrations_v1_without_preload_content=Raw([])),
        apps=FakeApi(list_all_source_app_v1_without_preload_content=listed,
                     list_access_profiles_for_source_app_v1_without_preload_content=profiles))


def test_cli(tmp_path, monkeypatch):
    isc = tenant()
    monkeypatch.setattr("isc_reporter.client.connect", lambda *args, **kwargs: isc)
    out = tmp_path / "kpi"
    assert cli.main(["onboarding", "--since", "2025-11-01", "--until", "2026-10-15", "--format", "xlsx",
                     "pdf",
                     "csv", "-o", str(out), "--log-dir", ""]) == 0
    read = isc.apps.called("list_access_profiles_for_source_app_v1_without_preload_content")
    assert len(read) == 8                                       # those of the new applications only
    for name in ("kpi.xlsx", "kpi.pdf", "kpi.csv", "kpi-sources.csv", "kpi-applications.csv"):
        assert (tmp_path / name).exists(), name
    with open(tmp_path / "kpi-applications.csv", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))
    assert len(rows) == 8 and {row["Access profiles"] for row in rows} == {"1"}

    from openpyxl import load_workbook

    book = load_workbook(tmp_path / "kpi.xlsx")
    assert book.sheetnames == ["Dashboard", "Indicators", "Per month", "New sources", "New applications",
                               "Chart data", "Read me"]

    assert cli.main(["kpi", "--months", "3", "--until", "2026-10-15", "--by", "week", "--no-access-profiles",
                     "--format", "csv", "-o", str(tmp_path / "weeks"), "--log-dir", ""]) == 0
    assert len(isc.apps.called("list_access_profiles_for_source_app_v1_without_preload_content")) == 8
    with open(tmp_path / "weeks.csv", encoding="utf-8-sig") as fh:
        assert next(csv.reader(fh, delimiter=";"))[0] == "Period"
    assert cli.main(["kpi", "--since", "2026-13-01", "--log-dir", ""]) == 2


def test_cli_when_the_applications_cannot_be_read(tmp_path, monkeypatch):
    monkeypatch.setattr("isc_reporter.client.connect", lambda *args, **kwargs: tenant(apps_status=403))
    out = tmp_path / "sources-only"
    assert cli.main(["onboarding", "--format", "xlsx", "csv", "-o", str(out), "--log-dir", ""]) == 0
    assert (tmp_path / "sources-only-sources.csv").exists()
    assert not (tmp_path / "sources-only-applications.csv").exists()
