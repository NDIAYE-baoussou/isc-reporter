"""Applications with the fields chosen: what is read, the columns, the access profiles, the CLI."""

import copy
import csv

import pytest

from conftest import FakeApi, FakeIsc, Raw
from isc_reporter import applications, cli, demo
from isc_reporter.errors import UsageError


def plain_apps() -> list[dict]:
    """The demo applications as the list API returns them: without their access profiles."""
    apps = copy.deepcopy(demo.sample_applications())
    for app in apps:
        app.pop("accessProfiles"), app.pop("accessProfileCount")
    apps[0]["customField"] = "kept"                                     # a field the model does not know
    return apps


def tenant(apps=None, profiles=None, status=200):
    if profiles is None:
        profiles = {app["id"]: app["accessProfiles"] for app in demo.sample_applications()}

    def listed(limit=None, offset=0, **kwargs):
        return Raw([] if offset else (apps if apps is not None else plain_apps()))

    def access(id, limit=None, offset=0, **kwargs):
        if status != 200:
            raise type("ApiException", (Exception,), {"status": status})("forbidden")
        return Raw([] if offset else profiles.get(id, []))

    return FakeIsc(apps=FakeApi(list_all_source_app_v1_without_preload_content=listed,
                                list_access_profiles_for_source_app_v1_without_preload_content=access))


def test_reading_the_applications():
    isc = tenant()
    apps = applications.fetch(isc, 'name sw "S"', ["s*", "HR*"])
    assert [a["name"] for a in apps] == ["HR Portal", "Salesforce",
                                         "SAP Finance"]          # by name, any case
    call = isc.apps.called("list_all_source_app_v1_without_preload_content")[0]
    assert call["filters"] == 'name sw "S"' and call["x_sail_point_experimental"] == "true"
    assert applications.add_access_profiles(isc, apps) == []
    assert [a["accessProfileCount"] for a in apps] == [2, 1, 1]
    assert applications.query_text('name sw "S"', ["s*"]) == 'filters: name sw "S"; name: s*'


def test_access_profiles_only_when_needed():
    assert applications.needs_access_profiles(None, None,
                                              None)                  # the default columns show them
    assert not applications.needs_access_profiles(["name", "owner.name"], None, None)
    assert applications.needs_access_profiles(["name"], ["accessProfileCount"], None)
    assert applications.needs_access_profiles(["name"], None, "access-profiles")
    assert applications.needs_access_profiles(["accessProfiles.sourceName"], None, None)


def test_the_columns_chosen():
    apps = demo.sample_applications()
    report = applications.build(apps, columns=["name", "owner.name", "accountSource.type",
                                               "accessProfileCount"])
    assert report.headers == ["Application", "Owner", "Account source type", "Access profiles"]
    assert report.rows()[3] == ["Salesforce", "", "SOURCE", 1]
    default = applications.build(apps)
    assert default.headers[:4] == ["Application", "Enabled", "In the Request Center", "Access requests"]
    assert dict(default.figures())["Without owner"] and "Access profiles per application" in [
        b.title for b in default.breakdowns]
    expanded = applications.build(apps, columns=["name"], expand="access-profiles")
    assert expanded.detail_headers()[:3] == ["Application", "Account source", "Access profile"]
    assert len(expanded.detail_rows()) == 7                     # 6 access profiles, and Legacy Finance
    with pytest.raises(UsageError):
        applications.build(apps, expand="entitlements")


def test_without_access_profiles_the_report_says_nothing_of_them():
    report = applications.build(plain_apps())
    assert "Access profiles" not in report.headers
    assert not any("Access profiles" in breakdown.title for breakdown in report.breakdowns)


def test_the_fields_that_can_be_chosen():
    apps = plain_apps()
    fields = {path: (header, what) for path, header, what in applications.available_fields(apps)}
    assert fields["owner.name"] == applications.FIELDS["owner.name"]
    assert fields["customField"] == ("Custom field", "returned by the tenant")
    assert "owner" not in fields and "accountSource.passwordPolicies" not in fields
    assert applications.unknown_fields(["name", "ownr.name", "customField"], apps) == ["ownr.name"]


def test_without_the_right_to_read_access_profiles():
    isc = tenant(status=403)
    apps = applications.fetch(isc)
    notes = applications.add_access_profiles(isc, apps)
    assert notes and "idn:app-roles:manage" in notes[0]
    assert all("accessProfiles" not in app for app in apps)
    assert len(isc.apps.called("list_access_profiles_for_source_app_v1_without_preload_content")) == 1
    report = applications.build(apps, notes=notes)
    assert ("Note", notes[0]) in report.figures()


def test_cli(tmp_path, monkeypatch, capsys):
    isc = tenant()
    monkeypatch.setattr("isc_reporter.client.connect", lambda *args, **kwargs: isc)
    out = tmp_path / "apps"
    assert cli.main(["applications", "--columns", "name,owner.name,accountSource.name", "--format", "csv",
                     "-o", str(out), "--log-dir", ""]) == 0
    assert not isc.apps.called("list_access_profiles_for_source_app_v1_without_preload_content")   # not asked
    with open(f"{out}.csv", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh, delimiter=";"))
    assert rows[0] == ["Application", "Owner", "Account source"] and rows[1][0] == "Active Directory"
    assert cli.main(["apps", "--expand", "access-profiles", "--name", "SAP*", "--format", "xlsx", "-o",
                     str(tmp_path / "sap"), "--log-dir", ""]) == 0
    assert (tmp_path / "sap.xlsx").exists()
    assert cli.main(["apps", "--list-fields", "--log-dir", ""]) == 0
    printed = capsys.readouterr().out
    assert "accountSource.name" in printed and "customField" in printed and "--columns" in printed
    assert cli.main(["apps", "--name", "Nothing*", "-o", str(out), "--log-dir", ""]) == 2
