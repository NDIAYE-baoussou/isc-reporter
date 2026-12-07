"""The distinct values of identity attributes and of their combinations."""

import csv

import pytest
from openpyxl import load_workbook

from conftest import FakeApi, FakeIsc
from isc_reporter import attribute_values as av
from isc_reporter import cli, role_analysis
from isc_reporter.errors import UsageError

DEFINITIONS = [{"name": "department", "displayName": "Department"},
               {"name": "jobCode", "displayName": "Job code"}, {"name": "jobName", "displayName": "Job name"},
               {"name": "employeeType"}, {"name": "groups", "displayName": "Groups"}]


def person(name, profile="Employees", **attributes):
    return {"id": name, "name": name, "displayName": name.title(), "identityProfile": {"name": profile},
            "attributes": attributes}


IDENTITIES = [
    person("ann", department="Finance", jobCode="200", jobName="Accountant", employeeType="Employee"),
    person("bob", department="Finance", jobCode="200", jobName="Accountant", employeeType="Intern"),
    person("cid", department="finance ", jobCode="200", jobName="Accounting Clerk", employeeType="Employee"),
    person("dan", "Contractors", department="IT", jobCode="17", jobName="Developer", groups=["A", "B"]),
    person("eve", "Contractors", jobCode="018", jobName="Developer"),
    person("fay", department="IT"),
]


def data(*specs, **changes):
    values = {"specs": [list(spec) for spec in specs] or [["department"]], "identities": IDENTITIES,
              "labels": {d["name"]: d.get("displayName", "") for d in DEFINITIONS}, "origin": "test"}
    return av.ValuesData(**{**values, **changes})


def test_parse():
    assert av.parse(["department", "jobCode+jobName", " jobCode + jobName "]) == [
        ["department"], ["jobCode", "jobName"], ["jobCode", "jobName"]]
    with pytest.raises(UsageError):
        av.parse(["+"])


def test_the_values_of_one_attribute():
    found = av.count(data(), ["department"])
    rows = {row["department"]: row for row in found.rows}
    assert [row["department"] for row in found.rows] == ["Finance", "IT", "finance ", av.NO_VALUE]
    assert (rows["Finance"]["Identities"], rows["Finance"]["Share"]) == (2, 2 / 6)
    assert rows["IT"]["Identity profiles"] == "Contractors: 1, Employees: 1"
    assert rows["Finance"]["Examples"] == "Ann, Bob"
    assert rows["Finance"]["To check"] == "'Finance' is also written 'finance '"
    assert rows["finance "]["To check"] == "extra spaces in 'finance '\n'finance ' is also written 'Finance'"
    assert (found.with_value, found.without, found.distinct, found.to_check) == (5, 1, 3, 2)
    groups = av.count(data(), ["groups"])                       # a multi-valued attribute: once per value
    assert [(row["groups"], row["Identities"]) for row in groups.rows] == [
        ("A", 1), ("B", 1), (av.NO_VALUE, 5)]


def test_the_values_of_a_combination():
    found = av.count(data(), ["jobCode", "jobName"])
    rows = {(row["jobCode"], row["jobName"]): row for row in found.rows}
    assert list(rows) == [("200", "Accountant"), ("018", "Developer"), ("17", "Developer"),   # most first
                          ("200", "Accounting Clerk"), (av.NO_VALUE, av.NO_VALUE)]
    assert rows[("200", "Accountant")]["To check"] == "jobCode '200' comes with 2 different jobName values"
    assert rows[("018", "Developer")]["To check"] == ("jobName 'Developer' comes with 2 different jobCode "
                                                      "values")
    assert rows[(av.NO_VALUE, av.NO_VALUE)]["Identities"] == 1                     # fay
    assert (found.with_value, found.without, found.distinct) == (5, 1, 4)
    partly = av.count(data(), ["department", "jobName"])                           # eve has no department
    assert ("(no value)", "Developer") in {(row["department"], row["jobName"]) for row in partly.rows}
    assert partly.with_value == 4 and partly.without == 0


def test_query_and_names_reach_the_tenant():
    isc = FakeIsc(identity_attributes=FakeApi(list_identity_attributes_v1=lambda include_system: DEFINITIONS),
                  search=FakeApi(search_post_v1=lambda search, limit: IDENTITIES[:limit]))
    found = av.fetch(isc, ["Department", "Job code+jobName"], 'attributes.employeeType:"Intern"')
    assert found.specs == [["department"], ["jobCode", "jobName"]]                 # display names resolved
    search = isc.search.called("search_post_v1")[0]["search"]
    assert search.query.query == 'attributes.employeeType:"Intern"' and not search.include_nested
    with pytest.raises(UsageError, match="unknown identity attribute"):
        av.fetch(isc, ["departement"])


def test_outputs(tmp_path):
    result = av.analyse(data(["department"], ["jobCode", "jobName"], ["employeeType"]))
    written = av.write_outputs(result, str(tmp_path), ("xlsx", "pdf", "csv"))
    names = {path.replace(str(tmp_path), "").replace("\\", "/").lstrip("/") for path in written}
    assert names == {"attribute-values.xlsx", "attribute-values.pdf", "value-mapping.csv",
                     "jobCode+jobName.csv"}
    book = load_workbook(tmp_path / "attribute-values.xlsx")
    assert book.sheetnames[:5] == ["Dashboard", "Summary", "department", "jobCode + jobName", "employeeType"]
    summary = [row for row in book["Summary"].iter_rows(min_row=2, values_only=True)]
    assert summary[0][:7] == ("department", "Department", 5, 1, 3, "Finance (2)", 2)
    with open(tmp_path / "jobCode+jobName.csv", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh, delimiter=";"))
    assert rows[0] == ["jobCode", "jobName", "Identities", "New jobCode", "New jobName"]
    assert rows[1] == ["200", "Accountant", "2", "", ""] and len(rows) == 5          # no (no value) line
    # the HR team fills value-mapping.csv: role-analysis reads it as it is
    mapping = (tmp_path / "value-mapping.csv").read_text(encoding="utf-8-sig")
    mapping = mapping.replace(";Finance;2;", ";Finance;2;FIN")
    (tmp_path / "value-mapping.csv").write_text(mapping, encoding="utf-8")
    read = role_analysis.read_value_map(str(tmp_path / "value-mapping.csv"))
    # 'finance ' (read without its space, its New value empty) does not erase the value given to 'Finance'
    assert read[("department", "finance")] == ["FIN"] and read[("employeetype", "intern")] is None
    assert ("department", av.NO_VALUE.lower()) not in read


def test_sheet_names_are_unique_and_valid():
    used = set(av.RESERVED)
    assert av._sheet_name("Summary", used) == "Summary (2)"
    assert av._sheet_name("a/b:c", used) == "a b c"
    long = "x" * 40
    assert (av._sheet_name(long, used), av._sheet_name(long, used)) == ("x" * 31, "x" * 27 + " (2)")


def test_cli(tmp_path, monkeypatch, capsys):
    isc = FakeIsc(identity_attributes=FakeApi(list_identity_attributes_v1=lambda include_system: DEFINITIONS),
                  search=FakeApi(search_post_v1=lambda search, limit: IDENTITIES[:limit]))
    monkeypatch.setattr("isc_reporter.client.connect", lambda *args, **kwargs: isc)
    out = tmp_path / "values"
    assert cli.main(["values", "department", "jobCode+jobName", "-q", "*", "-o", str(out),
                     "--log-dir", ""]) == 0
    assert (out / "attribute-values.xlsx").exists() and (out / "value-mapping.csv").exists()
    assert not (out / "attribute-values.pdf").exists()                             # xlsx and csv by default
    err = capsys.readouterr().err
    assert ("jobCode + jobName: 4 distinct value(s) over 5 identit(ies) with a value, 1 without; 4 to "
            "check") in err
    assert cli.main(["values", "+", "--log-dir", ""]) == 2
