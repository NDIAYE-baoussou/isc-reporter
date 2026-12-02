"""The onboarding report: the applications connected to ISC over a period, for management."""

import csv
from datetime import date, datetime, timezone

import pytest

from conftest import FakeApi, FakeIsc, Raw
from isc_reporter import cli, demo, onboarding
from isc_reporter.errors import UsageError
from isc_reporter.onboarding import PRODUCTION

NOW = datetime(2026, 10, 15, 12, tzinfo=timezone.utc)


def analysed(apps=True, mapping=None):
    sources, listed = demo.sample_onboarding(NOW)
    current, previous = onboarding.periods(today=NOW.date())
    data = onboarding.OnboardingData(sources, listed if apps else None, current, previous)
    return onboarding.analyse(data, mapping)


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


def test_the_environment_is_at_the_end_of_the_name():
    split = onboarding.split_name
    assert split("Cegid - QAL") == ("Cegid", "QAL")
    assert split("Cegid User") == ("Cegid User", PRODUCTION)
    assert split("  SAP  -  HR - UAT ") == ("SAP - HR", "UAT")
    assert split("Cegid – DEV") == ("Cegid", "DEV")                            # an en dash
    assert split("Cegid - PROD") == split("Cegid - prd") == ("Cegid", PRODUCTION)
    assert split("SAP-HR") == ("SAP-HR", PRODUCTION)                                # no spaces: one name
    assert split("Active Directory - Paris West") == ("Active Directory - Paris West", PRODUCTION)


def test_sources_grouped_in_applications():
    def source(name, day="2026-01-10"):
        return {"id": name, "name": name, "created": f"{day}T10:00:00Z"}

    names = ["Cegid User", "Cegid - QAL", "cegid - qal", "Cegid - DEV", "SAP", "SAP - QAL", "SAP Concur",
             "Workday HR", "Workday Finance", "Workday - UAT", "Okta - DEV", "Okta Workforce - QAL",
             "Okta Workforce Identity", "CGD Paie", "Coupa - QAL"]
    entries = [{"id": "a1", "name": "Cegid Payroll", "accountSource": {"id": "Cegid User"}},
               {"id": "a2", "name": "Concur", "accountSource": {"id": "SAP Concur"}},
               {"id": "a3", "name": "Unknown", "accountSource": {"id": "gone"}}]
    found = {app.name: app for app in onboarding.group([source(name) for name in names], entries,
                                                       {"cgd paie": ("Cegid", "Payroll")})}
    assert sorted(found) == ["Cegid", "Coupa", "Okta", "Okta Workforce", "SAP", "SAP Concur", "Workday"]
    cegid = found["Cegid"]
    assert cegid.ordered() == [PRODUCTION, "DEV", "Payroll", "QAL"]
    assert [s["name"] for s in cegid.production] == ["Cegid User"]                # starts with Cegid
    assert [s["name"] for s in cegid.environments["QAL"]] == ["Cegid - QAL", "cegid - qal"]   # any case
    assert [e["name"] for e in cegid.entries] == ["Cegid Payroll"]
    assert [s["name"] for s in found["SAP"].production] == ["SAP"]               # SAP Concur stays apart
    assert [e["name"] for e in found["SAP Concur"].entries] == ["Concur"]
    assert [s["name"] for s in found["Workday"].production] == ["Workday HR", "Workday Finance"]
    assert [s["name"] for s in found["Okta Workforce"].production] == ["Okta Workforce Identity"]  # longest
    assert found["Okta"].ordered() == ["DEV"] and not found["Coupa"].production
    assert found["Coupa"].in_progress(date(2026, 2, 1)) and not found["Coupa"].in_progress(date(2026, 1, 9))
    assert cegid.live == date(2026, 1, 10) and cegid.in_production(date(2026, 1, 10))


def test_figures_and_what_isc_does():
    result = analysed()
    figures = {r["Indicator"]: (r["This period"], r["Previous period"], r["Change"])
               for r in result.indicators}
    assert figures[onboarding.ONBOARDED] == (14, 4, "+10")
    assert figures[onboarding.AUTOMATIC] == (9, 2, "+7")
    assert figures[onboarding.REQUESTABLE] == (7, 3, "+4")
    assert figures[onboarding.CONNECTED] == (18, 5, "+13")
    assert figures[onboarding.TESTS] == (4, 1, "+3")                # Okta - DEV the year before
    assert figures[onboarding.LIVE] == (18, 4, "+14")
    assert figures[onboarding.PROGRESS] == (1, 1, "0")              # Coupa now, Okta then
    assert len(result.per_period) == 12                             # months without any included
    assert result.per_period[-1] == {"Period": "2026-10", "Applications onboarded": 1,
                                     "Environments connected": 1, "In production at the end": 18,
                                     "In progress at the end": 1}

    rows = {row["Application"]: row for row in result.rows}
    assert list(rows["Cegid"]) == onboarding.APPLICATION_COLUMNS
    assert {k: rows["Cegid"][k] for k in ("In production since", "Environments", "Accounts", "Names in ISC",
                                          "In the Request Center as", "Users can request it")} == {
        "In production since": "2026-08-01", "Environments": "Production, QAL", "Accounts": "Automatic",
        "Names in ISC": "Cegid User, Cegid - QAL", "In the Request Center as": "Cegid Payroll",
        "Users can request it": "yes"}
    assert rows["Okta"]["What ISC does"] == ("Account creation and changes, enable / disable, passwords, "
                                             "unlock, group creation. Sign-in to ISC with its accounts.")
    assert rows["Jira"]["What ISC does"] == "Account creation and changes, enable / disable."
    assert rows["Door Access"]["What ISC does"] == "Changes become tickets in ServiceNow."
    assert rows["Payroll Export"]["Accounts"] == "Manual"
    assert rows["Workday"]["What ISC does"] == "Identities come from it."
    assert rows["GitHub"]["Status"] == "Connection error"
    assert (rows["Expense App"]["Users can request it"], rows["Entra ID"]["Access profiles"]) == ("no", 5)
    assert "SAP" not in rows                                         # only a new QAL
    assert [row["Application"] for row in result.progress] == ["Coupa"]
    environments = {(row["Application"], row["Environment"]) for row in result.environments}
    assert {("SAP", "QAL"), ("Cegid", "QAL"), ("Cegid", PRODUCTION), ("Coupa", "QAL")} <= environments
    assert ("Okta", "DEV") not in environments                       # connected the year before

    kpis = {label: value for label, value, _ in onboarding._kpis(result)}
    assert kpis["Applications onboarded"] == "14  (+10 vs the period before)"
    assert kpis["Applications in production"] == "18  (14 new)"
    assert kpis["Environments connected"] == "18  (14 production, 4 test)"
    assert kpis["Automatic account management"] == "9 of 14 onboarded  (64%)"
    assert kpis["Connection errors"] == "1 of 14 onboarded"
    charts = {chart.title: chart for chart in onboarding._charts(result)}
    assert sum(charts["Applications onboarded per month"].series[0][1]) == 14
    assert charts["Environments connected"].categories == [PRODUCTION, "QAL"]
    how = charts["How their accounts are managed"]
    assert dict(zip(how.categories, how.series[0][1], strict=True)) == {
        "Automatic": 9, "Service desk": 2, "Manual": 1, "Identity source": 2}
    able = charts["What ISC does for them"]
    assert dict(zip(able.categories, able.series[0][1], strict=True))["Creates and changes accounts"] == 9
    text = " ".join(f"{label} {value}" for label, value in onboarding.build_dashboard(result).read_me)
    assert "source" not in " ".join(row["Indicator"] for row in result.indicators).lower()
    assert "Cegid User is the production of Cegid" in text


def test_without_the_request_center():
    result = analysed(apps=False)
    assert onboarding.REQUESTABLE not in {row["Indicator"] for row in result.indicators}
    assert "Users can request it" not in result.rows[0]
    board = onboarding.build_dashboard(result)
    assert [table.name for table in board.tables] == ["Indicators", "Per month", "Applications onboarded",
                                                      "Applications in progress", "Environments connected"]
    assert "Users can request them" not in {label for label, _, _ in board.kpis}
    assert any(label == "Request Center" for label, _ in board.read_me)


def test_mapping_file(tmp_path):
    path = tmp_path / "mapping.csv"
    path.write_text("Source;Application;Environment\nDoor Access;Badge System;\nCoupa - QAL;;UAT\n\n",
                    encoding="utf-8")
    mapping = onboarding.read_mapping(str(path))
    assert mapping == {"door access": ("Badge System", ""), "coupa - qal": ("", "UAT")}
    result = analysed(mapping=mapping)
    rows = {row["Application"]: row for row in result.rows}
    assert "Door Access" not in rows and rows["Badge System"]["Names in ISC"] == "Badge System, Door Access"
    assert result.progress[0]["Environments"] == "UAT" and result.mapped == 2
    assert onboarding.read_mapping(None) == {}
    (tmp_path / "wrong.csv").write_text("Application;Environment\nCegid;QAL\n", encoding="utf-8")
    with pytest.raises(UsageError):
        onboarding.read_mapping(str(tmp_path / "wrong.csv"))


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


def read_csv(path):
    with open(path, encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh, delimiter=";"))


def test_cli(tmp_path, monkeypatch):
    isc = tenant()
    monkeypatch.setattr("isc_reporter.client.connect", lambda *args, **kwargs: isc)
    out = tmp_path / "kpi"
    assert cli.main(["onboarding", "--since", "2025-11-01", "--until", "2026-10-15", "--format", "xlsx",
                     "pdf", "csv", "-o", str(out), "--log-dir", ""]) == 0
    read = isc.apps.called("list_access_profiles_for_source_app_v1_without_preload_content")
    assert len(read) == 9                          # those created in the period or on a source created then
    for name in ("kpi.xlsx", "kpi.pdf", "kpi.csv", "kpi-applications.csv", "kpi-in-progress.csv",
                 "kpi-environments.csv"):
        assert (tmp_path / name).exists(), name
    rows = read_csv(tmp_path / "kpi-applications.csv")
    assert len(rows) == 14 and list(rows[0]) == onboarding.APPLICATION_COLUMNS
    assert {row["Application"]: row["Access profiles"] for row in rows}["Cegid"] == "1"
    environments = read_csv(tmp_path / "kpi-environments.csv")
    assert list(environments[0])[:3] == ["Application", "Environment", "Name in ISC"]

    from openpyxl import load_workbook

    book = load_workbook(tmp_path / "kpi.xlsx")
    assert book.sheetnames == ["Dashboard", "Indicators", "Per month", "Applications onboarded",
                               "Applications in progress", "Environments connected", "Chart data", "Read me"]

    # the environments CSV, corrected, places the sources named otherwise
    mapping = tmp_path / "mapping.csv"
    with open(mapping, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(["Application", "Environment", "Name in ISC"])
        writer.writerow(["Badge System", "Production", "Door Access"])
    assert cli.main(["kpi", "--months", "3", "--until", "2026-10-15", "--by", "week", "--no-access-profiles",
                     "--mapping", str(mapping), "--format", "csv", "-o", str(tmp_path / "weeks"),
                     "--log-dir", ""]) == 0
    assert len(isc.apps.called("list_access_profiles_for_source_app_v1_without_preload_content")) == 9
    with open(tmp_path / "weeks.csv", encoding="utf-8-sig") as fh:
        assert next(csv.reader(fh, delimiter=";"))[0] == "Period"
    assert "Door Access" not in {row["Application"] for row in read_csv(tmp_path / "weeks-applications.csv")}
    assert cli.main(["kpi", "--since", "2026-13-01", "--log-dir", ""]) == 2
    assert cli.main(["kpi", "--mapping", str(tmp_path / "none.csv"), "--log-dir", ""]) == 2


def test_cli_when_the_request_center_cannot_be_read(tmp_path, monkeypatch):
    monkeypatch.setattr("isc_reporter.client.connect", lambda *args, **kwargs: tenant(apps_status=403))
    out = tmp_path / "no-center"
    assert cli.main(["onboarding", "--format", "xlsx", "csv", "-o", str(out), "--log-dir", ""]) == 0
    rows = read_csv(tmp_path / "no-center-applications.csv")
    assert rows and "Users can request it" not in rows[0]
