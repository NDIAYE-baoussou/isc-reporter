"""Sample reports from fictional data, to see what isc-reporter produces without a tenant.

Every name, id and value here is invented; the generator is seeded, so the output is the same
on every run.
"""

from __future__ import annotations

import copy
import os
import random
from datetime import datetime, timedelta, timezone

FIRST = [
    "Alice",
    "Bruno",
    "Chloe",
    "David",
    "Emma",
    "Farid",
    "Grace",
    "Hugo",
    "Ines",
    "Jonas",
    "Karima",
    "Leo",
    "Maya",
    "Nora",
    "Omar",
    "Paula",
    "Quentin",
    "Rita",
    "Samir",
    "Tess",
]
LAST = ["Martin", "Bernard", "Dubois", "Garcia", "Muller", "Rossi", "Silva", "Nowak", "Haddad", "Novak"]
DEPARTMENTS = ["Finance", "IT", "HR", "Sales", "Legal", "Operations", "Marketing"]
ROLES = [
    "Employee Base",
    "Finance Analyst",
    "IT Administrator",
    "HR Partner",
    "Sales Representative",
    "Auditor",
]
PROFILES = [
    "Finance - Read",
    "Finance - Approver",
    "VPN",
    "Mail",
    "CRM - User",
    "HR Portal",
    "Ticketing",
    "Wiki",
]
SOURCES = ["Active Directory", "SAP", "Salesforce"]


def _id(rng: random.Random) -> str:
    return "".join(rng.choice("0123456789abcdef") for _ in range(32))


def identities(rng: random.Random, count: int = 240) -> list[dict]:
    docs = []
    for i in range(count):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        access = [{"type": "ROLE", "id": r, "name": r} for r in rng.sample(ROLES, rng.randint(0, 2))]
        access += [
            {"type": "ACCESS_PROFILE", "id": p, "name": p} for p in rng.sample(PROFILES, rng.randint(0, 4))
        ]
        access += [
            {
                "type": "ENTITLEMENT",
                "id": f"e{n}",
                "name": f"GRP-{n:03d}",
                "displayName": f"GRP-{n:03d}",
                "source": {"name": rng.choice(SOURCES[:2])},
            }
            for n in rng.sample(range(60), rng.randint(0, 7))
        ]
        accounts = [
            {"name": f"{first[0]}{last}{i}".lower(), "source": {"name": s}}
            for s in rng.sample(SOURCES, rng.randint(1, 3))
        ]
        docs.append(
            {
                "id": _id(rng),
                "name": f"{first}.{last}{i}".lower(),
                "displayName": f"{first} {last}",
                "email": f"{first}.{last}{i}@example.com".lower(),
                "firstName": first,
                "lastName": last,
                "attributes": {
                    "uid": f"u{i:04d}",
                    "employeeNumber": f"E{i:05d}",
                    "department": rng.choice(DEPARTMENTS),
                    "cloudLifecycleState": rng.choice(["active"] * 9 + ["inactive", "prehire"]),
                },
                "identityProfile": {"name": rng.choice(["Employees", "Contractors"])},
                "manager": {"id": "m", "displayName": f"{rng.choice(FIRST)} {rng.choice(LAST)}"}
                if i % 9
                else None,
                "inactive": i % 17 == 0,
                "accessCount": len(access),
                "accountCount": len(accounts),
                "access": access,
                "accounts": accounts,
                "created": "2025-01-15T08:00:00Z",
            }
        )
    return docs


def campaigns(rng: random.Random, now: datetime):
    from isc_reporter.certification_reports import CertData

    reviewers = [f"{rng.choice(FIRST)} {rng.choice(LAST)}" for _ in range(8)]
    campaign_list, certs = [], []
    for number, (name, status, offset) in enumerate(
        [
            ("Q1 Manager Certification", "COMPLETED", -200),
            ("Q2 Manager Certification", "COMPLETED", -100),
            ("Q3 Manager Certification", "ACTIVE", -10),
            ("Privileged Access Review", "ACTIVE", 20),
            ("SAP Source Owner Review", "ACTIVE", 35),
            ("Q4 Manager Certification", "STAGED", 90),
        ]
    ):
        cid = f"c{number}"
        total = 0 if status == "STAGED" else rng.randint(4, 8)
        done = total if status == "COMPLETED" else rng.randint(0, total)
        campaign_list.append(
            {
                "id": cid,
                "name": name,
                "type": "MANAGER" if "Manager" in name else "SEARCH",
                "status": status,
                "created": f"{(now + timedelta(days=offset - 30)):%Y-%m-%d}T08:00:00Z",
                "deadline": f"{(now + timedelta(days=offset)):%Y-%m-%d}T23:59:59Z",
                "totalCertifications": total,
                "completedCertifications": done,
                "autoRevokeAllowed": True,
            }
        )
        for c in range(total):
            decisions = rng.randint(8, 40)
            made = decisions if c < done else rng.randint(0, decisions)
            revoked = rng.randint(0, max(1, made // 6))
            role_total = rng.randint(1, 4)
            role_made = min(role_total, made)
            certs.append(
                {
                    "id": f"{cid}-{c}",
                    "campaign": {"id": cid, "name": name},
                    "reviewer": {
                        "name": reviewers[(number + c) % len(reviewers)],
                        "email": "reviewer@example.com",
                    },
                    "identitiesCompleted": 3 if c < done else 1,
                    "identitiesTotal": 3,
                    "decisionsMade": made,
                    "decisionsTotal": decisions,
                    "due": f"{(now + timedelta(days=offset)):%Y-%m-%d}T23:59:59Z",
                    "signed": f"{now:%Y-%m-%d}T10:00:00Z" if c < done else None,
                    "completed": c < done,
                    "phase": "SIGNED" if c < done else "ACTIVE",
                    "decisionSummary": {
                        "entitlementsApproved": made - role_made - revoked,
                        "entitlementsRevoked": revoked,
                        "rolesApproved": role_made,
                        "entitlementDecisionsMade": made - role_made,
                        "entitlementDecisionsTotal": decisions - role_total,
                        "roleDecisionsMade": role_made,
                        "roleDecisionsTotal": role_total,
                    },
                }
            )
    filters = [
        {
            "id": "f1",
            "name": "Privileged entitlements only",
            "mode": "INCLUSION",
            "criteriaList": [{"type": "ENTITLEMENT", "operation": "EQUALS", "value": "privileged"}],
        }
    ]
    return CertData(campaign_list, certs, filters=filters, now=now, origin="demo", scope="all statuses")


def history(rng: random.Random, now: datetime, people: list[dict]):
    from isc_reporter.attribute_history import HistoryData

    start = now - timedelta(days=30)
    data = HistoryData(start, now, ["department", "manager", "location"], identities=people[:60])
    for person in people[:60]:
        for _ in range(rng.choice([0, 0, 1, 1, 2])):
            attribute = rng.choice(["department", "manager", "location"])
            values = {
                "department": DEPARTMENTS,
                "manager": [f"{first} {last}" for first in FIRST[:6] for last in LAST[:2]],
                "location": ["Paris", "Lyon", "Brussels", "Geneva", "Casablanca"],
            }[attribute]
            old, new = rng.sample(values, 2)
            moment = start + timedelta(days=rng.randint(0, 29), hours=rng.randint(7, 19))
            data.changes.append(
                {"identity": person, "time": moment, "attribute": attribute, "old": old, "new": new}
            )
    data.changes.sort(key=lambda c: c["time"])
    data.origin = "demo"
    return data


def sample_policies() -> list[dict]:
    """Provisioning policies of two fictional sources (they read identity attributes)."""
    def read(name):
        return {"type": "identityAttribute", "attributes": {"name": name}}

    return [
        {"source": "Active Directory", "name": "Account", "usageType": "CREATE", "fields": [
            {"name": "sAMAccountName", "transform": {"type": "rule", "attributes": {
                "name": "Create Unique LDAP Attribute", "template": "{firstname}.{lastname}"}}},
            {"name": "mail", "transform": read("email")},
            {"name": "department", "transform": read("department")},
            {"name": "displayName", "transform": read("displayName")},
            {"name": "password", "type": "secret", "isRequired": True}]},
        {"source": "Active Directory", "name": "Update", "usageType": "UPDATE", "fields": [
            {"name": "manager", "transform": {"type": "getReferenceIdentityAttribute", "attributes": {
                "uid": "manager", "attributeName": "uid"}}},
            {"name": "department", "transform": read("department")}]},
    ]


def sample_lifecycle():
    """Lifecycle states of the two demo profiles: what each one enables, disables or deletes, with
    a few configuration mistakes for the checks (a leaver state that removes nothing, a disabled state
    the mapping can return, a source that no longer exists)."""
    from isc_reporter.lifecycle import Lifecycle

    def state(name, identity_state, count, *actions, enabled=True, granted=(), remove_all=False,
              notify=("notifyManagers",), priority=10):
        return {"name": name.title(), "technicalName": name, "enabled": enabled,
                "identityState": identity_state, "identityCount": count, "priority": priority,
                "accountActions": list(actions),
                "accessProfileIds": list(granted),
                "accessActionConfiguration": {"removeAllAccessEnabled": remove_all},
                "emailNotificationOption": {key: True for key in notify}}

    def act(action, sources=(), all_sources=False, excluded=()):
        return {"action": action, "sourceIds": list(sources), "allSources": all_sources,
                "excludeSourceIds": list(excluded)}

    sources = {name: name for name in ("HR System", "Active Directory", "SAP", "Salesforce",
                                       "Contractor Register")}
    employees = [
        state("prehire", None, 0, enabled=False, notify=(), priority=5),
        state("active", "ACTIVE", 1754, act("ENABLE", all_sources=True),
              granted=["birthright", "hr-self-service"], priority=10),
        state("inactive", "INACTIVE_SHORT_TERM", 61, act("DISABLE", all_sources=True, excluded=["HR System"]),
              priority=20),
        state("gardenLeave", "INACTIVE_SHORT_TERM", 4, priority=30),
        state("terminated", "INACTIVE_LONG_TERM", 21, act("DELETE", ["Active Directory"]),
              act("DISABLE", ["SAP", "2c9180835d2e5168015d32f890ca1581"]), remove_all=True,
              notify=("notifyManagers", "notifyAllAdmins"), priority=40),
    ]
    contractors = [
        state("active", "ACTIVE", 280, act("ENABLE", ["Contractor Register", "Active Directory"]),
              priority=10),
        state("inactive", "INACTIVE_SHORT_TERM", 32, act("DISABLE", all_sources=True), priority=20),
    ]
    return Lifecycle({"Employees": employees, "Contractors": contractors}, sources,
                     {"birthright": "Birthright - Active Directory",
                      "hr-self-service": "HR Portal - Self service"})


def sample_lifecycle_report():
    """The demo profiles with a lifecycle worth documenting. Employees: their state follows their hire and
    end dates and their HR status, in a Velocity template. Contractors: their state is copied from their
    register. Workflows run on a change of state, or set one; roles, a segment, a transform, a provisioning
    policy and a connector rule use the states. Mistakes for the checks: a leave state that removes nothing,
    a state copied as is, a workflow on a state that does not exist and one on a transition the mapping
    never makes."""
    from isc_reporter.criteria import Objects
    from isc_reporter.lifecycle import Lifecycle
    from isc_reporter.lifecycle_report import LifecycleData

    profiles, transforms = copy.deepcopy(sample_profiles())
    lifecycle = sample_lifecycle()
    states = copy.deepcopy(lifecycle.states)
    for profile, found in states.items():
        for state in found:
            state["id"] = f"{profile}-{state['technicalName']}"
            if state["technicalName"] == "prehire":
                state.update(enabled=True, identityCount=37, description="Hired, not started yet.")
            elif state["technicalName"] == "gardenLeave":
                state.update(name="Garden leave", description="On leave or sabbatical.")

    def account(attribute, source="HR System"):
        return {"type": "accountAttribute", "attributes": {"sourceName": source, "attributeName": attribute}}

    def reached(attribute, today="now"):
        date = {"type": "reference", "attributes": {"id": "Date to ISO8601", "input": account(attribute)}}
        return {"type": "dateCompare", "attributes": {
            "firstDate": date, "secondDate": today, "operator": "LTE", "positiveCondition": "yes",
            "negativeCondition": "no"}}

    transforms["Employee lifecycle"] = {"name": "Employee lifecycle", "type": "static", "attributes": {
        "requiresPeriodicRefresh": True,
        "longGone": reached("endDate", {"type": "dateMath", "attributes": {"expression": "now-30d"}}),
        "ended": reached("endDate"), "started": reached("hireDate"), "status": account("status"),
        "value": "#if($longGone == 'yes')terminated#elseif($ended == 'yes')inactive"
                 "#elseif($status == 'LEAVE' || $status == 'SABBATICAL')gardenLeave"
                 "#elseif($started == 'yes')active#{else}prehire#end"}}
    transforms["AD account status"] = {"name": "AD account status", "type": "lookup", "attributes": {
        "input": {"type": "identityAttribute", "attributes": {"name": "cloudLifecycleState"}},
        "table": {"active": "Enabled", "gardenLeave": "Suspended", "default": "Disabled"}}}
    for mapping in profiles[0]["identityAttributeConfig"]["attributeTransforms"]:
        if mapping["identityAttributeName"] == "cloudLifecycleState":
            mapping["transformDefinition"] = {"type": "reference", "attributes": {"id": "Employee lifecycle"}}
    policies = sample_policies()
    policies[1]["fields"].append({"name": "extensionAttribute5", "transform": {
        "type": "reference", "attributes": {"id": "AD account status"}}})
    objects = sample_criteria()

    def on_change(name, condition, enabled=True, *steps):
        return {"id": name.lower().replace(" ", "-"), "name": name, "enabled": enabled,
                "trigger": {"type": "EVENT", "attributes": {
                    "id": "idn:identity-attributes-changed",
                    "filter.$": f"$.changes[?(@.attribute == 'cloudLifecycleState' && {condition})]"}},
                "definition": {"start": steps[0][0] if steps else "End", "steps": dict(steps)}}

    email = ("Send email", {"actionId": "sp:send-email", "type": "action",
                            "attributes": {"recipientEmailList.$": "$.trigger.identity.manager.email",
                                           "subject": "Your team member is leaving"}})
    workflows = [
        *objects.workflows,
        on_change("Notify the manager of a leaver", "@.newValue == 'inactive'", True, email),
        on_change("Rehire review", "@.oldValue == 'terminated' && @.newValue == 'active'", True, email),
        on_change("Archive the mailbox of retired staff", "@.newValue == 'retired'", False, email),
        {"id": "suspend", "name": "Suspend on a security incident", "enabled": True,
         "trigger": {"type": "EXTERNAL", "attributes": {"id": "idn:external-http"}},
         "definition": {"start": "Set lifecycle state", "steps": {"Set lifecycle state": {
             "actionId": "sp:http", "type": "action", "attributes": {
                 "method": "post", "url": "https://example.api.identitynow.com/v2025/identities/"
                                          "{{$.trigger.identityId}}/set-lifecycle-state",
                 "jsonRequestBody": {"lifecycleStateId": "Employees-inactive"}}}}}},
    ]
    script = ('if ("terminated".equals(identity.getAttribute("cloudLifecycleState"))) {\n'
              '  plan.add("distinguishedName", "OU=Leavers,DC=example,DC=com");\n}')
    rules = [*objects.rules, {"id": "ad-before-disable", "name": "AD Before Disable",
                              "type": "BeforeProvisioning",
                              "sourceCode": {"version": "1.0", "script": script}}]
    def on_state(operation, value):
        return {"operation": operation, "stringValue": value,
                "key": {"type": "IDENTITY", "property": "attribute.cloudLifecycleState"}}

    def by_state(ident, name, node):
        return {"id": ident, "name": name, "enabled": True, "membership": {"type": "STANDARD",
                                                                           "criteria": node}}

    roles = [*objects.roles, by_state("alumni", "Alumni portal", on_state("EQUALS", "terminated")),
             by_state("building", "Building access", {"operation": "OR", "children": [
                 on_state("EQUALS", "active"), on_state("EQUALS", "gardenLeave")]}),
             by_state("expenses", "Expense tool", {"operation": "AND", "children": [
                 on_state("NOT_EQUALS", "inactive"), on_state("NOT_EQUALS", "terminated")]})]
    segments = [*objects.segments, {"id": "onboarding", "name": "Onboarding", "active": True,
                                    "visibilityCriteria": {"expression": {
                                        "operator": "EQUALS", "attribute": "cloudLifecycleState",
                                        "value": {"type": "STRING", "value": "prehire"}}}}]
    found = Objects(roles, segments, workflows=workflows, rules=rules)
    every = Lifecycle(states, lifecycle.sources, lifecycle.access_profiles)
    return LifecycleData(profiles, transforms, every, policies, found, origin="demo")


def sample_source_doc():
    """The fictional tenant for the documentation of its sources: the sources with their status, account
    schemas, provisioning policies and correlation, the identity profiles of the lifecycle demo, and the
    roles, access profiles, workflows and rules that use the sources. Mistakes for the checks: SAP
    correlates on and writes an identity attribute no profile computes, Salesforce writes another one and
    correlates nothing, the contractor register lacks an attribute a mapping reads."""
    from isc_reporter.criteria import Objects
    from isc_reporter.source_doc import SourceDocData
    from isc_reporter.source_status import CORRELATION, POLICIES

    now = datetime(2026, 10, 15, 12, tzinfo=timezone.utc)
    status = sample_sources(now)
    people = sample_lifecycle_report()
    shared = sample_criteria()
    sources = copy.deepcopy(status.sources)
    by_name = {source["name"]: source for source in sources}

    def schema(account_id, account_name, *attributes, entitlements=(), groups=()):
        items = [{"name": a, "type": "STRING"} for a in dict.fromkeys((account_id, account_name,
                                                                       *attributes))]
        items += [{"name": e, "type": "STRING", "isMulti": True, "isEntitlement": True} for e in entitlements]
        found = [{"name": "account", "nativeObjectType": "User", "identityAttribute": account_id,
                  "displayAttribute": account_name, "attributes": items}]
        return found + [{"name": group, "nativeObjectType": group, "attributes": []} for group in groups]

    def read(name):
        return {"type": "identityAttribute", "attributes": {"name": name}}

    def policy(usage, *fields):
        return {"name": f"{usage.title()} account", "usageType": usage,
                "fields": [{"name": n, "transform": t} if t else {"name": n} for n, t in fields]}

    schemas = {
        "Active Directory": schema("sAMAccountName", "distinguishedName", "mail", "department", "displayName",
                                   "title", "employeeID", "manager", "description", "extensionAttribute5",
                                   "telephoneNumber", "lastLogon", entitlements=["memberOf"],
                                   groups=["group"]),
        "SAP": schema("USERNAME", "USERNAME", "EMAIL", "PERNR", "FIRSTNAME", "LASTNAME", "LOCKED",
                      entitlements=["ROLES"], groups=["role"]),
        "Salesforce": schema("Username", "Username", "Email", "Title", "IsActive", entitlements=["ProfileId"],
                             groups=["profile"]),
        "Badge System": schema("badgeId", "badgeId", "badgeOwner", "site", "status"),
        "Legacy Finance": schema("userId", "userId", "userMail", "costCenter"),
        "HR System": schema("employeeId", "employeeId", "givenName", "surname", "mail", "department",
                            "managerId", "hireDate", "endDate", "status", "jobCode", "location"),
        "Contractor Register": schema("login", "login", "email", "status", "endDate", "company"),
    }
    policies = {"Active Directory": [{k: v for k, v in p.items() if k != "source"} for p in people.policies]
                + [policy("DISABLE", ("description", {"type": "static", "attributes": {
                    "value": "Disabled by ISC"}}))],
                "SAP": [policy("CREATE", ("USERNAME", read("uid")), ("EMAIL", read("email")),
                               ("FIRSTNAME", read("firstname")), ("LASTNAME", read("lastname")),
                               ("PERNR", read("employeeNumber")))],
                "Salesforce": [policy("UPDATE", ("Title", read("title")))]}
    correlation = {"Active Directory": [("uid", "employeeID")], "SAP": [("employeeNumber", "PERNR")],
                   "Badge System": [("email", "badgeOwner")], "Legacy Finance": [("email", "userMail")],
                   "HR System": [("uid", "employeeId")], "Contractor Register": [("uid", "login")]}
    for name, source in by_name.items():
        source["schemas"] = schemas[name]
        source["provisioningPolicies"] = policies.get(name, [])
        pairs = correlation.get(name, [])
        source["correlationConfig"] = {"attributeAssignments": [
            {"property": identity, "value": account, "operation": "EQ"} for identity, account in pairs]}
        status.details[name][POLICIES] = source["provisioningPolicies"]
        status.details[name][CORRELATION] = source["correlationConfig"]
    by_name["HR System"]["connectorAttributes"] = {"buildMapRule": "HR System Build Map"}
    sap = {"type": "SOURCE", "id": "SAP", "name": "SAP"}
    access_profiles = [*shared.access_profiles, {
        "id": "sap-finance", "name": "SAP - Finance user", "enabled": True, "requestable": True,
        "source": sap,
        "entitlements": [{"type": "ENTITLEMENT", "id": "fi-display", "name": "FI_DISPLAY"},
                         {"type": "ENTITLEMENT", "id": "fi-post", "name": "FI_POST"}], "segments": []}]
    roles = copy.deepcopy(people.objects.roles)
    for role in roles:
        if role["name"] == "Finance Analyst":
            role["accessProfiles"] = [{"type": "ACCESS_PROFILE", "id": "sap-finance",
                                       "name": "SAP - Finance user"}]
    objects = Objects(roles, people.objects.segments, access_profiles=access_profiles,
                      sod_policies=shared.sod_policies, workflows=people.objects.workflows,
                      rules=people.objects.rules,
                      password_policies=shared.password_policies)
    status.sources = sources
    return SourceDocData(sources, [s["id"] for s in sources], people.profiles, people.transforms,
                         people.states,
                         objects, status, origin="demo")


def sample_workflow_doc():
    """The workflows of the fictional tenant, with its workflow library, its runs and the objects they name.
    A mover workflow branches on the department; a leaver workflow disables accounts and opens a ticket in
    clear text (http://) with a token; a weekly report loops over identities and sends a key in its URL;
    a workflow started from outside asks the manager in a form, with no default branch; another runs on
    every change of every identity; a disabled one goes to a step that does not exist, has a step nothing
    leads to and names a source that does not exist. The lifecycle demo's workflows complete them."""
    from isc_reporter.workflow_doc import WorkflowDocData, catalogue

    people = sample_lifecycle_report()
    shared = sample_source_doc()
    owner = {"type": "IDENTITY", "id": "alex-admin", "name": "Alex Admin"}

    def workflow(ident, name, trigger, start, steps, runs=0, failures=0, enabled=True, **extra):
        return {"id": ident, "name": name, "enabled": enabled, "owner": owner, "executionCount": runs,
                "failureCount": failures, "created": "2026-03-02T09:30:00.000Z",
                "modified": "2026-09-21T16:05:00.000Z", "modifiedBy": owner, "trigger": trigger,
                "definition": {"start": start, "steps": steps}, **extra}

    def changed(condition=None):
        attributes = {"id": "idn:identity-attributes-changed"}
        return {"type": "EVENT", "attributes": {**attributes,
                                                "filter.$": condition} if condition else attributes}

    def action(action_id, attributes, after):
        return {"actionId": action_id, "type": "action", "attributes": attributes, "nextStep": after}

    end = {"type": "success"}
    workflows = [
        workflow("mover", "Mover: department change", changed("$.changes[?(@.attribute == 'department')]"),
                 "Get Identity", {
                     "Get Identity": action("sp:get-identity", {"id.$": "$.trigger.identity.id"},
                                            "Joins Finance?"),
                     "Joins Finance?": {"type": "choice", "choiceList": [
                         {"comparator": "StringEquals", "variableA.$": "$.getIdentity.attributes.department",
                          "valueB": "Finance", "nextStep": "Request SAP access"}],
                                        "defaultStep": "Notify the manager"},
                     "Request SAP access": action("sp:access:manage", {
                         "requestType": "GRANT_ACCESS", "accessProfileIds": ["sap-finance"],
                         "requestedFor.$": "$.trigger.identity.id", "comment": "Moved to Finance"},
                         "Notify the manager"),
                     "Notify the manager": action("sp:send-email", {
                         "recipientId.$": "$.getIdentity.managerRef.id",
                         "subject": "Your team member changed department",
                         "body": "<p>{{$.getIdentity.attributes.displayName}} now works in "
                                 "{{$.getIdentity.attributes.department}}.</p>"}, "End"),
                     "End": end}, 42, 1,
                 description="Gives the access of the new department and tells the manager."),
        workflow("leaver", "Leaver: disable accounts and open a ticket",
                 changed("$.changes[?(@.attribute == 'cloudLifecycleState' && @.newValue == 'terminated')]"),
                 "Get Accounts", {
                     "Get Accounts": action("sp:get-accounts", {"identityId.$": "$.trigger.identity.id"},
                                            "Disable AD account"),
                     "Disable AD account": action("sp:manage-account", {
                         "operation": "disable", "sourceId": "Active Directory",
                         "accounts.$": "$.getAccounts.accounts"}, "Open a ServiceNow ticket"),
                     "Open a ServiceNow ticket": action("sp:http", {
                         "method": "post", "url": "http://servicenow.example.com/api/now/table/incident",
                         "authenticationType": "BearerToken", "bearerToken": "demo-token-not-a-secret",
                         "jsonRequestBody": {"short_description": "Leaver: {{$.trigger.identity.name}}"}},
                                                        "End"),
                     "End": end}, 18, 4),
        workflow("weekly-report", "Weekly access report", {"type": "SCHEDULED", "attributes": {
            "frequency": "weekly", "weeklyDays": ["Monday"], "weeklyTimes": ["08:00"],
            "timeZone": "Europe/Paris"}},
                 "Get active identities", {
                     "Get active identities": action("sp:get-identities", {
                         "searchQuery": "attributes.cloudLifecycleState:active"}, "Each identity"),
                     "Each identity": action("sp:loop", {
                         "input.$": "$.getActiveIdentities.identities", "start": "Get Access", "steps": {
                             "Get Access": action("sp:get-access", {"identityId.$": "$.loop.loopInput.id"},
                                                  "Next identity"),
                             "Next identity": end}}, "Upload the report"),
                     "Upload the report": action("sp:http", {
                         "method": "post",
                         "url": "https://reports.example.com/upload?format=csv&apikey=demo-key-1",
                         "authenticationType": "NoAuth"}, "End"),
                     "End": end}, 30, 0),
        workflow("on-demand-access", "On-demand access with approval", {"type": "EXTERNAL", "attributes": {
            "id": "idn:external-http", "clientId": "3f7c-demo-client",
            "url": "https://example.api.identitynow.com/beta/workflows/execute/external/on-demand-access"}},
                 "Ask the manager", {
                     "Ask the manager": action("sp:interactive-form", {
                         "formDefinitionId": "access-justification", "recipients.$": "$.trigger.managerId"},
                         "Approved?"),
                     "Approved?": {"type": "choice", "choiceList": [
                         {"comparator": "BooleanEquals", "variableA.$": "$.askTheManager.formData.approved",
                          "valueB": True, "nextStep": "Grant the role"}]},
                     "Grant the role": action("sp:access:manage", {
                         "requestType": "GRANT_ACCESS", "roleIds": ["HR Partner"],
                         "requestedFor.$": "$.trigger.identityId"}, "End"),
                     "End": end}, 6, 0),
        workflow("warehouse-sync", "Sync every change to the data warehouse", changed(),
                 "Send to the warehouse", {
            "Send to the warehouse": action("sp:http", {
                "method": "post", "url": "https://dwh.example.com/identities",
                "requestHeaders": [{"key": "x-api-key", "value": "demo-key-2"}],
                "jsonRequestBody": {"identity.$": "$.trigger.identity", "changes.$": "$.changes"}}, "End"),
            "End": end}, 12804, 3),
        workflow("badge-request", "Old badge request", {"type": "EVENT",
                                                        "attributes": {"id": "idn:identity-created"}},
                 "Create the badge", {
                     "Create the badge": action("sp:manage-account", {
                         "operation": "create", "sourceId": "badge-legacy",
                         "identityId.$": "$.trigger.identity.id"}, "Notify security"),
                     "Clean up": action("sp:send-email", {"recipientEmailList": ["security@example.com"],
                                                          "subject": "Badge removed"}, "End"),
                     "End": end}, 0, 0, enabled=False),
    ]
    workflows += copy.deepcopy(people.objects.workflows)
    library = {
        "sp:get-identity": ("Get Identity", "Gets the attributes of an identity."),
        "sp:get-identities": ("Get Identities", "Gets the identities a search query finds."),
        "sp:get-accounts": ("Get Accounts", "Gets the accounts of an identity."),
        "sp:get-access": ("Get Access", "Gets the roles, access profiles and entitlements of an identity."),
        "sp:access:manage": ("Manage Access", "Requests or revokes access for an identity."),
        "sp:manage-account": ("Manage Accounts", "Enables, disables, unlocks or deletes accounts."),
        "sp:send-email": ("Send Email", "Sends an email to identities or addresses."),
        "sp:http": ("HTTP Request", "Calls an API of another system."),
        "sp:interactive-form": ("Form", "Asks someone to fill in a form."),
        "sp:loop": ("Loop", "Runs steps for each item of a list."),
        "idn:identity-attributes-changed": ("Identity Attributes Changed",
                                            "Attributes of an identity changed."),
        "idn:identity-created": ("Identity Created", "An identity was created."),
        "idn:source-account-aggregation-completed": ("Account Aggregation Completed",
                                                     "An account aggregation of a source ended."),
        "idn:external-http": ("External Trigger", "A call to the workflow's own URL, with an OAuth client."),
    }
    attributes = [{"name": m["identityAttributeName"]} for p in people.profiles
                  for m in p["identityAttributeConfig"]["attributeTransforms"]]
    names, named, read = catalogue(
        shared.sources, shared.objects.roles, shared.objects.access_profiles,
        [{"id": "hr-operations", "name": "HR Operations"}], [{"id": "access-justification",
                                                              "name": "Access justification"}],
        people.profiles, people.states.states, workflows, people.objects.rules, attributes)
    runs = {"leaver": [{"startTime": "2026-10-14T09:00:12.000Z", "closeTime": "2026-10-14T09:00:40.000Z",
                        "status": "Failed"},
                       {"startTime": "2026-10-09T09:00:05.000Z", "closeTime": "2026-10-09T09:01:02.000Z",
                        "status": "Completed"}],
            "mover": [{"startTime": "2026-10-13T15:22:00.000Z", "closeTime": "2026-10-13T15:22:31.000Z",
                       "status": "Completed"}],
            "weekly-report": [{"startTime": "2026-10-12T06:00:00.000Z",
                               "closeTime": "2026-10-12T06:04:10.000Z",
                               "status": "Completed"}]}
    return WorkflowDocData(workflows, [w["id"] for w in workflows], names, named, read, library, runs, "demo")


def sample_applications() -> list[dict]:
    """The applications of the fictional tenant with their access profiles: one disabled, one hidden from the
    Request Center and without owner, one with no access profile."""
    def profile(name, source, entitlements, requestable=True):
        return {"id": name.lower().replace(" ", "-"), "name": name, "sourceName": source,
                "requestable": requestable,
                "disabled": False, "entitlementCount": entitlements, "description": ""}

    def app(ident, name, source, owner, profiles, enabled=True, center=True, description=""):
        return {"id": ident, "cloudAppId": str(9100 + len(ident)), "name": name, "description": description,
                "enabled": enabled, "appCenterEnabled": center, "provisionRequestEnabled": enabled and center,
                "matchAllAccounts": False, "created": "2025-04-02T08:15:00.000Z",
                "modified": "2026-09-30T14:40:00.000Z",
                "accountSource": {"id": source, "type": "SOURCE", "name": source, "useForPasswordManagement":
                                  source == "Active Directory", "passwordPolicies": []},
                "owner": {"type": "IDENTITY", "id": owner.lower().replace(" ", "-"),
                          "name": owner} if owner else None,
                "accessProfiles": profiles, "accessProfileCount": len(profiles)}

    return [
        app("app-ad", "Active Directory", "Active Directory", "Alex Admin",
            [profile("Birthright - Active Directory", "Active Directory", 1, False),
             profile("AD - VPN users", "Active Directory", 2)], description="Windows sign-in, email and VPN"),
        app("app-hr", "HR Portal", "HR System", "Morgan Lee",
            [profile("HR Portal - Self service", "HR System", 1), profile("HR Portal - Administration",
                                                                          "HR System", 3)]),
        app("app-legacy", "Legacy Finance", "Legacy Finance", "Grace Rossi", [], enabled=False,
            description="Read-only since the move to SAP"),
        app("app-sf", "Salesforce", "Salesforce", "", [profile("Salesforce - Sales user", "Salesforce", 2)],
            center=False),
        app("app-sap", "SAP Finance", "SAP", "Grace Rossi", [profile("SAP - Finance user", "SAP", 2)]),
    ]


def sample_config_doc():
    """All the configuration of the fictional tenant in one page: its sources, mappings, lifecycle states and
    workflows."""
    from isc_reporter import config_doc, lifecycle_report, mappings_html, source_doc, workflow_doc

    people = sample_lifecycle_report()             # the same profiles and transforms in every area
    areas = [config_doc.sources_area(source_doc.analyse(sample_source_doc())),
             config_doc.mappings_area(mappings_html.page_data(people.profiles, people.transforms,
                                                              origin="demo",
                                                              policies=people.policies)),
             config_doc.lifecycle_area(lifecycle_report.analyse(people)),
             config_doc.workflows_area(workflow_doc.analyse(sample_workflow_doc()))]
    return config_doc.ConfigDoc("demo", areas)


def sample_snapshot():
    """The configuration of the fictional tenant as a snapshot: identity profiles with their lifecycle
    states, transforms, identity attributes, sources with their provisioning policies and account
    correlation, roles and a segment. A source holds a password, to show it redacted."""
    from isc_reporter.identity_profiles import STANDARD_NAMES
    from isc_reporter.snapshot import Snapshot

    profiles, transforms = sample_profiles()
    states = sample_lifecycle().states
    for profile in profiles:
        profile["lifecycleStates"] = states.get(profile["id"], [])
    objects = sample_criteria()
    policies: dict[str, list[dict]] = {}
    for policy in sample_policies():
        policies.setdefault(policy["source"], []).append({k: v for k, v in policy.items() if k != "source"})
    sources = [{**source, "connector": "active-directory" if source["name"] == "Active Directory" else
                "delimited-file", "provisioningPolicies": policies.get(source["name"], [])}
               for source in objects.sources]
    sources[0]["connectorAttributes"] = {"host": "dc01.example.com", "user": "svc-isc@example.com",
                                         "password": "2:ACP:ZGVtby1vbmx5LW5vdC1hLXNlY3JldA==",
                                         "encrypted": "password", "healthy": True}
    attributes = [{"name": name, "displayName": label, "standard": True, "system": False, "type": "string",
                   "multi": False, "searchable": True} for name, label in STANDARD_NAMES.items()]
    return Snapshot("demo", {"transforms": list(transforms.values()), "identity-profiles": profiles,
                             "identity-attributes": attributes, "sources": sources, "roles": objects.roles,
                             "access-profiles": objects.access_profiles, "segments": objects.segments,
                             "connector-rules": objects.rules, "workflows": objects.workflows,
                             "sod-policies": objects.sod_policies,
                             "password-policies": objects.password_policies})


def sample_sources(now: datetime):
    """The sources of the fictional tenant with their status: Active Directory and SAP provisioned by their
    connector on two clusters, SAP in error with a failed aggregation, Salesforce without correlation nor
    schedule, a badge system provisioned by service desk tickets, a legacy application by manual work items,
    and two authoritative files, one of them with a high delete threshold."""
    from isc_reporter.source_status import SourceData

    def ago(**delta):
        return (now - timedelta(**delta)).isoformat()

    def source(name, kind, connection, features, status, cluster=None, authoritative=False, threshold=10,
               owner="Hugo Martin", correlated=True, **extra):
        correlation = {"type": "ACCOUNT_CORRELATION_CONFIG", "id": f"{name} correlation",
                       "name": f"{name} correlation"}
        return {"id": name, "name": name, "type": kind, "connectorName": kind.replace(" - Direct", ""),
                "connectionType": connection, "features": features, "authoritative": authoritative,
                "healthy": status == "SOURCE_STATE_HEALTHY", "status": status, "since": ago(minutes=40),
                "deleteThreshold": threshold, "owner": {"type": "IDENTITY", "id": owner, "name": owner},
                "accountCorrelationConfig": correlation if correlated else None,
                "cluster": {"type": "CLUSTER", "id": cluster, "name": cluster} if cluster else None,
                "created": "2024-03-04T09:00:00Z", "modified": ago(days=20), **extra}

    def task(status, **delta):
        refused = {"locale": "en-US", "message": "Connection refused: sap-prd.example.com:3300"}
        messages = [{"type": "ERROR", "key": "err", "localizedText": refused}] if status == "ERROR" else []
        return {"completionStatus": status, "created": ago(**delta), "completed": ago(**delta),
                "messages": messages}

    def policy(usage, *fields):
        return {"name": f"{usage.title()} account", "usageType": usage,
                "fields": [{"name": f} for f in fields]}

    def details(accounts, uncorrelated, aggregation, schedules=(), policies=(), assignments=(), sync=None):
        pairs = [{"property": p, "value": v, "operation": "EQ"} for p, v in assignments]
        timed = [{"type": t, "cronExpression": c} for t, c in schedules]
        return {"policies": list(policies), "schedules": timed,
                "correlation": {"attributeAssignments": pairs} if pairs else {}, "accounts": accounts,
                "uncorrelated": uncorrelated, "aggregation": aggregation, "sync": sync}

    direct = ["PROVISIONING", "SYNC_PROVISIONING", "ENABLE", "UNLOCK", "PASSWORD", "AUTHENTICATE",
              "DIRECT_PERMISSIONS", "GROUP_PROVISIONING", "MANAGER_LOOKUP", "SEARCH"]
    synced = [{"name": n, "displayName": d, "enabled": e, "target": t} for n, d, e, t in (
        ("email", "Email", True, "mail"), ("department", "Department", True, "department"),
        ("title", "Title", True, "title"), ("manager", "Manager", False, "manager"),
        ("phone", "Phone", False, "telephoneNumber"),
        ("location", "Location", False, "physicalDeliveryOfficeName"))]
    healthy, file = "SOURCE_STATE_HEALTHY", "Delimited File"
    sources = [
        source("Active Directory", "Active Directory - Direct", "direct", direct, healthy, "Paris cluster",
               beforeProvisioningRule={"type": "RULE", "id": "ad-bp", "name": "AD Before Provisioning"}),
        source("SAP", "SAP - Direct", "direct", ["PROVISIONING", "ENABLE", "PASSWORD", "UNLOCK"],
               "SOURCE_STATE_ERROR_SOURCE", "Lyon cluster", owner="Grace Rossi"),
        source("Salesforce", "Salesforce", "direct", ["PROVISIONING", "ENABLE", "ACCOUNT_ONLY_REQUEST"],
               healthy, correlated=False, owner="Omar Haddad"),
        source("Badge System", file, "file", ["NO_RANDOM_ACCESS", "DISCOVER_SCHEMA"], healthy,
               owner="Ines Silva"),
        source("Legacy Finance", file, "file", ["NO_RANDOM_ACCESS"], "SOURCE_STATE_UNCHECKED_SOURCE",
               owner="Paula Nowak"),
        source("HR System", file, "file", ["NO_RANDOM_ACCESS"], healthy, authoritative=True, threshold=100,
               managerCorrelationMapping={"accountAttributeName": "managerId",
                                          "identityAttributeName": "uid"}),
        source("Contractor Register", file, "file", ["NO_RANDOM_ACCESS"], healthy, authoritative=True),
    ]
    ad_policies = [policy("CREATE", "distinguishedName", "sAMAccountName", "mail", "password"),
                   policy("UPDATE", "department", "title"), policy("DISABLE", "description")]
    ad_schedules = [("ACCOUNT_AGGREGATION", "0 0 * * * ?"), ("GROUP_AGGREGATION", "0 0 1 * * ?")]
    data = {
        "Active Directory": details(1820, 37, task("SUCCESS", hours=2), ad_schedules, ad_policies,
                                    [("employeeNumber", "employeeID")], synced),
        "SAP": details(640, 12, task("ERROR", days=3), [("ACCOUNT_AGGREGATION", "0 0 2 * * ?")],
                       [policy("CREATE", "USERNAME", "EMAIL")], [("employeeNumber", "PERNR")], []),
        "Salesforce": details(310, 64, task("SUCCESS", days=12), [], [policy("UPDATE", "Title")], sync=[]),
        "Badge System": details(420, 3, task("SUCCESS", days=1), [], [], [("employeeNumber", "badgeOwner")]),
        "Legacy Finance": details(95, 0, task("WARNING", days=40), [], [], [("email", "userMail")]),
        "HR System": details(2034, 0, task("SUCCESS", hours=7), [], [], [("employeeNumber", "employeeId")]),
        "Contractor Register": details(312, 0, task("SUCCESS", hours=7), [], [], [("employeeNumber", "id")]),
    }
    clusters = {
        "Paris cluster": {"id": "Paris cluster", "name": "Paris cluster", "clientType": "CCG",
                          "status": "NORMAL", "clientIds": ["va-paris-1", "va-paris-2"],
                          "currentInstalledReleaseVersion": "2026.10.1"},
        "Lyon cluster": {"id": "Lyon cluster", "name": "Lyon cluster", "clientType": "CCG",
                         "status": "WARNING", "clientIds": ["va-lyon-1"],
                         "currentInstalledReleaseVersion": "2026.08.3",
                         "updatePackage": "2026.10.1"},
    }
    return SourceData(sources, data, clusters, {"Badge System": "ServiceNow"}, now=now, origin="demo")


def sample_onboarding(now: datetime):
    """``(sources, applications)`` for the onboarding report: those of the fictional tenant, created over
    two years, and the ones onboarded in the last year (Okta, Entra ID, ServiceNow, Workday...), one of them
    in error, one provisioned by service desk tickets, one by hand. Some have test environments, named
    `` - QAL`` or `` - DEV``: Cegid, whose production is Cegid User, connected after its QAL; a QAL added
    to SAP; Coupa, only in QAL."""
    from isc_reporter.source_status import SourceData

    status = sample_sources(now)

    def day(age: int) -> str:
        return (now - timedelta(days=age)).isoformat()

    def source(name, connector, connection, features, age, owner, state="SOURCE_STATE_HEALTHY",
               authoritative=False):
        return {"id": name, "name": name, "type": connector, "connectorName": connector,
                "connectionType": connection, "features": features, "authoritative": authoritative,
                "healthy": state == "SOURCE_STATE_HEALTHY", "status": state,
                "owner": {"type": "IDENTITY", "id": owner, "name": owner}, "created": day(age)}

    def app(name, account_source, owner, profiles, age, center=True):
        return {"id": "app-" + name.lower().replace(" ", "-"), "name": name, "description": "",
                "enabled": True, "appCenterEnabled": center, "provisionRequestEnabled": center,
                "created": day(age), "accountSource": {"type": "SOURCE", "id": account_source,
                                                       "name": account_source},
                "owner": {"type": "IDENTITY", "id": owner, "name": owner}, "accessProfileCount": profiles}

    full = ["PROVISIONING", "SYNC_PROVISIONING", "ENABLE", "PASSWORD", "UNLOCK", "GROUP_PROVISIONING"]
    ages = {"HR System": 700, "Active Directory": 690, "Legacy Finance": 650, "SAP": 420, "Salesforce": 300,
            "Badge System": 200, "Contractor Register": 120}
    sources = [{**s, "created": day(ages[s["name"]])} for s in status.sources] + [
        source("Okta", "Okta", "direct", [*full, "AUTHENTICATE"], 330, "Alex Admin"),
        source("Oracle EBS", "Oracle E-Business Suite", "direct", ["PROVISIONING", "ENABLE", "PASSWORD"], 270,
               "Grace Rossi"),
        source("Jira", "Atlassian Cloud", "direct", ["PROVISIONING", "ENABLE", "ACCOUNT_ONLY_REQUEST"], 240,
               "Omar Haddad"),
        source("Payroll Export", "Delimited File", "file", ["NO_RANDOM_ACCESS"], 230, "Paula Nowak"),
        source("GitHub", "GitHub", "direct", ["PROVISIONING", "GROUP_PROVISIONING"], 150, "Omar Haddad",
               "SOURCE_STATE_ERROR_SOURCE"),
        source("Entra ID", "Microsoft Entra ID", "direct", [*full, "AUTHENTICATE"], 95, "Alex Admin"),
        source("Workday", "Workday", "direct", ["NO_RANDOM_ACCESS"], 60, "Morgan Lee", authoritative=True),
        source("Expense App", "Web Services", "direct", ["PROVISIONING", "ENABLE"], 40, "Grace Rossi"),
        source("ServiceNow", "ServiceNow", "direct", ["PROVISIONING", "ENABLE", "GROUP_PROVISIONING"], 25,
               "Ines Silva"),
        source("Door Access", "JDBC", "direct", ["NO_RANDOM_ACCESS"], 10, "Ines Silva"),
        source("Okta - DEV", "Okta", "direct", full, 400, "Alex Admin"),
        source("Cegid - QAL", "Web Services", "direct", ["PROVISIONING", "ENABLE", "PASSWORD"], 200,
               "Paula Nowak"),
        source("Cegid User", "Web Services", "direct", ["PROVISIONING", "ENABLE", "PASSWORD"], 75,
               "Paula Nowak"),
        source("SAP - QAL", "SAP", "direct", ["PROVISIONING", "ENABLE", "PASSWORD", "UNLOCK"], 100,
               "Grace Rossi"),
        source("ServiceNow - QAL", "ServiceNow", "direct", ["PROVISIONING", "ENABLE", "GROUP_PROVISIONING"],
               45,
               "Ines Silva"),
        source("Coupa - QAL", "Web Services", "direct", ["PROVISIONING", "ENABLE"], 15, "Grace Rossi"),
    ]
    desks = {**status.service_desks, "Door Access": "ServiceNow"}
    app_ages = {"app-ad": 680, "app-hr": 690, "app-legacy": 640, "app-sf": 290, "app-sap": 410}
    apps = [{**a, "created": day(app_ages[a["id"]])} for a in sample_applications()] + [
        app("Okta", "Okta", "Alex Admin", 2, 320),
        app("Oracle Financials", "Oracle EBS", "Grace Rossi", 3, 260),
        app("Jira", "Jira", "Omar Haddad", 2, 235), app("GitHub", "GitHub", "Omar Haddad", 4, 140),
        app("Microsoft 365", "Entra ID", "Alex Admin", 5, 90),
        app("Expenses", "Expense App", "Grace Rossi", 1, 35, center=False),
        app("ServiceNow", "ServiceNow", "Ines Silva", 2, 20),
        app("Cegid Payroll", "Cegid User", "Paula Nowak", 2, 70),
    ]
    data = SourceData(sources, clusters=status.clusters, service_desks=desks, quick=True, now=now,
                      origin="demo")
    return data, apps


def sample_transform_analysis() -> tuple[list[dict], dict[str, dict], list[dict]]:
    """The demo profiles, transforms and policies, with what a tenant collects over the years:
    duplicates, a transform that only calls another one, a lookup without default, nested and
    unreachable choices, double case changes, a block repeated in two places, a loop, a transform
    reading one source used by two profiles, a transform repeating another one for a given input, a
    value recomputed every night for nothing."""
    profiles, transforms = sample_profiles()
    policies = sample_policies()

    def account(attribute, source="HR System"):
        return {"type": "accountAttribute", "attributes": {"sourceName": source, "attributeName": attribute}}

    def reference(name, given=None):
        return {"type": "reference", "attributes": {"id": name, **({"input": given} if given else {})}}

    def lower(given):
        return {"type": "lower", "attributes": {"input": given}}

    def mapping(name, definition):
        return {"identityAttributeName": name, "transformDefinition": definition}

    def named(name, kind, **attributes):
        return {"name": name, "type": kind, "attributes": attributes}

    nickname = {"type": "concat", "attributes": {"values": [lower(account("givenName")), ".",
                                                             lower(account("surname"))]}}
    for transform in (
            named("Lowercase", "lower"), named("To lower case", "lower"),
            named("Lowercase email", "lower", input=account("mail", "Active Directory")),
            named("Lower (old name)", "reference", id="Lowercase"),
            named("Country name", "lookup", table={"FR": "France", "DE": "Germany", "IT": "Italy"}),
            named("HR department", "upper", input=account("department")),
            named("Hire date", "dateFormat", inputFormat="yyyy-MM-dd", outputFormat="yyyy-MM-dd",
                  input=account("hireDate")),
            named("Loop A", "upper", input=reference("Loop B")),
            named("Loop B", "lower", input=reference("Loop A"))):
        transforms[transform["name"]] = transform
    phone = {"type": "firstValid", "attributes": {"values": [
        {"type": "firstValid", "attributes": {"values": [account("mobile"), account("phone")]}},
        "none", account("telephoneNumber", "Active Directory")]}}
    employees, contractors = profiles
    employees["identityAttributeConfig"]["attributeTransforms"] += [
        mapping("country", reference("Country name", account("country"))),
        mapping("phone", phone),
        mapping("login", lower(lower(account("sAMAccountName", "Active Directory")))),
        mapping("alias", nickname),
        mapping("costCenter", reference("HR department")),
        mapping("hireDate", reference("Hire date")),
        mapping("category", {"type": "static", "attributes": {
            "value": "#if($department == 'IT')Technical#{else}Business#end"}}),
        mapping("workEmail", reference("Lowercase email")),
        mapping("jobTitle", {"type": "upper", "attributes": {"input": account("jobTitle"),
                                                             "requiresPeriodicRefresh": True}}),
    ]
    contractors["identityAttributeConfig"]["attributeTransforms"] += [
        mapping("costCenter", reference("HR department")),
        mapping("login", reference("To lower case", account("login", "Contractor Register"))),
    ]
    policies[0]["fields"] += [
        {"name": "mailNickname", "transform": copy.deepcopy(nickname)},
        {"name": "company", "transform": reference("Lower (old name)", account("company"))}]
    return profiles, transforms, policies


def sample_criteria():
    """The configuration objects of the fictional tenant that may depend on the HR source: roles, a segment,
    sources with their correlation and provisioning policies, access profiles and entitlements, an SoD
    policy, workflows, connector rules and a password policy."""
    from isc_reporter.criteria import Objects

    hr = {"type": "SOURCE", "id": "HR System", "name": "HR System"}
    ad = {"type": "SOURCE", "id": "Active Directory", "name": "Active Directory"}
    entitlements = [{"id": key, "name": name, "privileged": privileged, "source": hr}
                    for key, name, privileged in (("hr-portal-user", "HR Portal User", False),
                                                  ("hr-portal-admin", "HR Portal Admin", True),
                                                  ("payroll-approver", "Payroll Approver", True),
                                                  ("hr-reports", "HR Reports Viewer", False))]
    granted = {e["id"]: {"type": "ENTITLEMENT", "id": e["id"], "name": e["name"]} for e in entitlements}
    access_profiles = [
        {"id": "hr-self-service", "name": "HR Portal - Self service", "enabled": True, "requestable": False,
         "source": hr, "entitlements": [granted["hr-portal-user"]], "segments": []},
        {"id": "hr-administration", "name": "HR Portal - Administration", "enabled": True,
         "requestable": True, "source": hr,
         "entitlements": [granted["hr-portal-admin"], granted["payroll-approver"]],
         "segments": ["Finance applications"]},
        {"id": "birthright", "name": "Birthright - Active Directory", "enabled": True, "requestable": False,
         "source": ad,
         "entitlements": [{"type": "ENTITLEMENT", "id": "domain-users", "name": "Domain Users"}]},
    ]
    sod_policies = [{
        "id": "payroll-sod", "name": "Payroll approval versus HR administration", "state": "ENFORCED",
        "type": "CONFLICTING_ACCESS_BASED", "conflictingAccessCriteria": {
            "leftCriteria": {"name": "Payroll approval", "criteriaList": [granted["payroll-approver"]]},
            "rightCriteria": {"name": "HR administration", "criteriaList": [granted["hr-portal-admin"]]}}}]
    workflows = [
        {"id": "hr-aggregation-alert", "name": "Alert when the HR aggregation fails", "enabled": True,
         "trigger": {"type": "EVENT", "attributes": {
             "id": "idn:source-account-aggregation-completed",
             "filter.$": "$[?(@.source.name == 'HR System' && @.status == 'Error')]"}},
         "definition": {"start": "Send email", "steps": {
             "Send email": {"actionId": "sp:send-email", "attributes": {"subject": "HR aggregation failed"},
                            "nextStep": "End", "type": "action"},
             "End": {"type": "success"}}}},
        {"id": "welcome", "name": "Welcome new joiners", "enabled": True,
         "trigger": {"type": "EVENT", "attributes": {"id": "idn:identity-created"}},
         "definition": {"start": "Send email", "steps": {
             "Send email": {"actionId": "sp:send-email", "attributes": {"subject": "Welcome"},
                            "type": "action"}}}},
    ]
    rules = [
        {"id": "hr-build-map", "name": "HR System Build Map", "type": "BuildMap", "sourceCode": {
            "version": "1.0", "script": "Map map = DelimitedFileConnector.defaultBuildMap(cols, record);\n"
                                        "return map;"}},
        {"id": "ad-before-create", "name": "AD Before Create", "type": "ConnectorBeforeCreate",
         "sourceCode": {
            "version": "1.0", "script": 'Link hr = identity.getLink("HR System");\n'
                                        'return hr.getAttribute("employeeId");'}},
    ]
    password_policies = [{"id": "default-password", "name": "Default policy", "minLength": 12,
                          "maxLength": 64, "sourceIds": ["Active Directory", "HR System"]}]

    def leaf(attribute, value, kind="IDENTITY", source=None):
        key = {"type": kind, "property": f"attribute.{attribute}", **({"sourceId": source} if source else {})}
        # a list: one of its values, as ISC gives several values of one criterion
        return {"operation": "EQUALS", "key": key, **({"values": value} if isinstance(value, list)
                                                      else {"stringValue": value})}

    def role(name, criteria, enabled=True, **extra):
        membership = {"type": "STANDARD", "criteria": criteria} if criteria else None
        return {"id": name, "name": name, "enabled": enabled, "membership": membership, **extra}

    roles = [
        role("Finance Analyst", {"operation": "AND", "children": [
            leaf("department", "Finance"), leaf("cloudLifecycleState", ["active", "joiner"])]}),
        role("HR Partner", {"operation": "OR", "children": [
            leaf("department", "HR"), leaf("jobCode", "HRBP", "ACCOUNT", "HR System")]},
             accessProfiles=[{"type": "ACCESS_PROFILE", "id": "hr-administration",
                              "name": "HR Portal - Administration"}]),
        role("Remote Access", leaf("location", "Remote")),
        role("Sales Legacy", leaf("department", "Sales"), enabled=False),
        role("Regional Access", None, dimensional=True, dimensions=[
            {"id": "Operations", "name": "Operations", "parentId": "Regional Access",
             "membership": {"type": "STANDARD", "criteria": leaf("department", "Operations")}}]),
        role("Payroll Approvers", None, requestable=True,                   # requested: no criteria
             entitlements=[{"type": "ENTITLEMENT", "id": "payroll-approver", "name": "Payroll Approver"}]),
    ]
    segments = [{"id": "Finance applications", "name": "Finance applications", "active": True,
                 "visibilityCriteria": {"expression": {"operator": "EQUALS", "attribute": "department",
                                                       "value": {"type": "STRING", "value": "Finance"}}}}]
    policies: dict[str, list[dict]] = {}
    for policy in sample_policies():
        policies.setdefault(policy["source"], []).append({k: v for k, v in policy.items() if k != "source"})
    schema = ["employeeId", "givenName", "surname", "mail", "department", "managerId", "hireDate", "status",
              "jobCode", "location"]
    sources = [
        {"id": "Active Directory", "name": "Active Directory", "connectorName": "Active Directory",
         "features": ["PROVISIONING", "ENABLE", "PASSWORD", "SYNC_PROVISIONING"],
         "correlationConfig": {
             "attributeAssignments": [{"property": "uid", "value": "employeeID", "operation": "EQ"}]},
         "provisioningPolicies": policies.get("Active Directory", [])},
        {"id": "HR System", "name": "HR System", "connectorName": "Delimited File", "authoritative": True,
         "owner": {"type": "IDENTITY", "id": "hr-owner", "name": "Morgan Lee"},
         "managementWorkgroup": {"type": "GOVERNANCE_GROUP", "id": "hr-operations", "name": "HR Operations"},
         "features": ["NO_RANDOM_ACCESS", "DISCOVER_SCHEMA"], "deleteThreshold": 10,
         "connectorAttributes": {"buildMapRule": "HR System Build Map"},
         "schemas": [{"name": "account",
                      "attributes": [{"name": name, "type": "STRING"} for name in schema]}],
         "correlationConfig": {
             "attributeAssignments": [{"property": "uid", "value": "employeeId", "operation": "EQ"}]},
         "managerCorrelationMapping": {"accountAttributeName": "managerId", "identityAttributeName": "uid"},
         "provisioningPolicies": []},
    ]
    return Objects(roles, segments, sources, access_profiles=access_profiles, sod_policies=sod_policies,
                   workflows=workflows, rules=rules, password_policies=password_policies,
                   entitlements=entitlements)


def sample_profiles() -> tuple[list[dict], dict[str, dict]]:
    def account(attribute, source="HR System"):
        return {"type": "accountAttribute", "attributes": {"sourceName": source, "attributeName": attribute}}

    def mapping(name, definition):
        return {"identityAttributeName": name, "transformDefinition": definition}

    def reference(name, given=None):
        return {"type": "reference", "attributes": {"id": name, **({"input": given} if given else {})}}

    def identity(name):
        return {"type": "identityAttribute", "attributes": {"name": name}}

    def profile(name, source, priority, mappings, count):
        return {
            "id": name,
            "name": name,
            "priority": priority,
            "identityCount": count,
            "authoritativeSource": {"type": "SOURCE", "id": source, "name": source},
            "owner": {"name": "IAM Team"},
            "identityAttributeConfig": {"attributeTransforms": mappings},
        }

    employees = profile(
        "Employees",
        "HR System",
        10,
        [
            mapping("uid", account("employeeId")),
            mapping("email", {"type": "firstValid", "attributes": {"values": [
                account("mail", "Active Directory"), reference("Build email")]}}),
            mapping("firstname", reference("Normalize name", account("givenName"))),
            mapping("lastname", reference("Normalize name", account("surname"))),
            mapping(
                "displayName",
                {
                    "type": "concat",
                    "attributes": {
                        "values": [
                            account("givenName"),
                            {"type": "static", "attributes": {"value": " "}},
                            account("surname"),
                        ]
                    },
                },
            ),
            mapping("department", account("department")),
            mapping("manager", account("managerId")),
            mapping(
                "startDate",
                {"type": "reference", "attributes": {"id": "Date to ISO8601", "input": account("hireDate")}},
            ),
            mapping("cloudLifecycleState", {"type": "reference", "attributes": {"id": "Lifecycle state"}}),
        ],
        1840,
    )
    contractors = profile(
        "Contractors",
        "Contractor Register",
        20,
        [
            mapping("uid", account("login", "Contractor Register")),
            mapping("email", account("email", "Contractor Register")),
            mapping("lastname", reference("Normalize name", account("lastName", "Contractor Register"))),
            mapping("cloudLifecycleState", account("status", "Contractor Register")),
        ],
        312,
    )
    transforms = {
        "Remove accents": {"name": "Remove accents", "type": "decomposeDiacriticalMarks", "attributes": {}},
        "Clean name": {"name": "Clean name", "type": "trim",
                       "attributes": {"input": reference("Remove accents")}},
        "Normalize name": {"name": "Normalize name", "type": "normalizeNames",
                           "attributes": {"input": reference("Clean name")}},
        "Build email": {"name": "Build email", "type": "lower", "attributes": {"input": {
            "type": "concat", "attributes": {"values": [identity("firstname"), ".", identity("lastname"),
                                                         "@example.com"]}}}},
        "Department code (old)": {"name": "Department code (old)", "type": "lookup",
                                  "attributes": {"table": {"Finance": "FIN", "IT": "ITS", "default": "OTH"}}},
        "Date to ISO8601": {
            "name": "Date to ISO8601",
            "type": "dateFormat",
            "attributes": {"inputFormat": "dd/MM/yyyy", "outputFormat": "ISO8601"},
        },
        "Lifecycle state": {
            "name": "Lifecycle state",
            "type": "dateCompare",
            "attributes": {
                "firstDate": {"type": "reference",
                              "attributes": {"id": "Date to ISO8601", "input": account("hireDate")}},
                "secondDate": "now",
                "operator": "LTE",
                "positiveCondition": "active",
                "negativeCondition": "prehire",
            },
        },
    }
    return [employees, contractors], transforms


def sync_accounts(rng: random.Random, people: list[dict]) -> tuple[list[dict], dict[str, dict]]:
    """Active Directory accounts of the fictional identities, some of them out of date, and the
    identities (by id) as the attribute synchronization forecast reads them."""
    accounts, by_id = [], {}
    for person in people:
        if not any(a["source"]["name"] == "Active Directory" for a in person["accounts"]):
            continue
        identity = person
        mail, department, display = person["email"], person["attributes"]["department"], person["displayName"]
        roll = rng.random()
        if roll < 0.12:                                    # moved, but AD was never updated
            department = rng.choice([d for d in DEPARTMENTS if d != department])
        elif roll < 0.16:
            mail = mail.upper()
        elif roll < 0.22:                                  # display name never filled in AD
            display = ""
        elif roll < 0.24:                                  # department lost in HR: AD would be cleared
            attributes = {k: v for k, v in person["attributes"].items() if k != "department"}
            identity = {**person, "attributes": attributes}
        by_id[person["id"]] = identity
        accounts.append({
            "id": _id(rng), "name": person["name"], "identityId": person["id"],
            "nativeIdentity": f"CN={person['displayName']},OU=Users,DC=example,DC=com",
            "disabled": bool(person.get("inactive")),
            "attributes": {"mail": mail, "department": department, "displayName": display},
        })
    for name in ("svc-backup", "test.user01", "old.contractor"):     # no identity: left out
        accounts.append({"id": _id(rng), "name": name, "identityId": None, "uncorrelated": True,
                         "nativeIdentity": f"CN={name},OU=Service,DC=example,DC=com",
                         "attributes": {"department": "IT", "displayName": name}})
    return accounts, by_id


def sample_leavers(rng: random.Random, people: list[dict], today):
    """The fictional identities in the 'inactive' state, some of their accounts still enabled, and
    lifecycle states that disable Active Directory and SAP for employees, everything for contractors."""
    from isc_reporter.leavers import LeaverData

    def inactive(*actions):
        return {"inactive": {"technicalName": "inactive", "identityState": "INACTIVE_SHORT_TERM",
                             "accountActions": list(actions)}}

    lifecycle = {"Employees": inactive({"action": "DISABLE", "sourceIds": ["Active Directory", "SAP"]}),
                 "Contractors": inactive({"action": "DISABLE", "allSources": True})}
    identities = []
    for person in people:
        if person["attributes"]["cloudLifecycleState"] != "inactive":
            continue
        profile = person["identityProfile"]["name"]
        left = today - timedelta(days=rng.randint(1, 60))
        accounts = [{"id": _id(rng), "name": a["name"], "accountId": a["name"],
                     "source": {"id": a["source"]["name"], "name": a["source"]["name"]},
                     "disabled": rng.random() < 0.6, "privileged": rng.random() < 0.08}
                    for a in person["accounts"]]
        identities.append({**person, "identityProfile": {"id": profile, "name": profile},
                           "attributes": {**person["attributes"], "endDate": left.isoformat()},
                           "accounts": accounts})
    return LeaverData(["inactive"], identities, lifecycle, {name: name for name in lifecycle}, {},
                      "endDate", 3, today, origin="demo")


def sample_externals(rng: random.Random, people: list[dict], today):
    """The fictional contractors: some on a non-employee source, some interns on a delimited file
    (dd/MM/yyyy end dates). Their contracts ended at various dates. Among those that ended long ago, some
    leave something behind (an enabled account elsewhere, an access profile, people they manage, an
    active lifecycle state), and some cannot be deleted (a contract extended on the identity, an
    identity of another profile, no non-employee record, an unreadable date)."""
    from isc_reporter.externals import DELIMITED, NON_EMPLOYEE, ExternalData, Settings, SourceInfo

    def states(name):
        return {name: {"technicalName": name, "identityState": "INACTIVE_SHORT_TERM"},
                "active": {"technicalName": "active", "identityState": "ACTIVE"}}

    contractors = SourceInfo("contractors", "Contractors", NON_EMPLOYEE, "nelm-contractors",
                             {"Contractors": "Contractors"})
    interns = SourceInfo("interns", "Interns", DELIMITED, "", {"Interns": "Interns"})
    accounts: dict[str, list[dict]] = {contractors.id: [], interns.id: []}
    records: dict[str, list[dict]] = {contractors.id: []}
    identities, managed = {}, {}
    externals = [p for p in people if p["identityProfile"]["name"] == "Contractors"][:48]
    for n, person in enumerate(externals):
        source = interns if n % 4 == 0 else contractors
        days = rng.choice([-90, -10, 12, 40, 75, 120, 180, 260, 400, 650])
        if n % 7 == 3 or n % 9 == 2 or n % 10 == 7 or n % 11 == 4 or n % 16 == 13 or n % 17 == 6 or n == 21:
            days = 200                                  # left long ago, with something to look at
        end = today - timedelta(days=days)
        login = person["name"].replace(".", "")
        account = {"id": _id(rng), "name": login, "nativeIdentity": login, "identityId": person["id"],
                   "identity": {"id": person["id"], "name": person["name"]}, "attributes": {}}
        if source is interns:
            account["attributes"]["endDate"] = "TBD" if n == 12 else end.strftime("%d/%m/%Y")
        elif n == 21:                                   # no non-employee record
            account["attributes"]["endDate"] = end.isoformat()
        else:
            records[source.id].append({"id": _id(rng), "accountName": login,
                                       "endDate": None if n % 13 == 5 else end.isoformat() + "T00:00:00Z"})
        accounts[source.id].append(account)
        others = [{"id": _id(rng), "accountId": login, "privileged": n % 14 == 3,
                   "source": {"id": a["source"]["name"], "name": a["source"]["name"]},
                   "disabled": not (days < 0 or n % 7 == 3)} for a in person["accounts"]]
        state = "active" if days < 0 or n % 9 == 2 or n % 16 == 13 else "inactive"
        identity_end = today + timedelta(days=30) if n % 9 == 2 else end          # contract extended
        profile = "Employees" if n % 10 == 7 and source is contractors else source.name
        identities[person["id"]] = {
            **person, "identityProfile": {"id": profile, "name": profile}, "accounts": others,
            "attributes": {**person["attributes"], "cloudLifecycleState": state,
                           "endDate": identity_end.isoformat()},
            "owns": {"accessProfiles": [{"id": "ap"}]} if n % 11 == 4 else {}}
        if n % 17 == 6:
            managed[person["id"]] = 2
    badge = "temp-badge-07"
    accounts[contractors.id].append({"id": _id(rng), "name": badge, "nativeIdentity": badge,
                                     "uncorrelated": True, "attributes": {}})
    records[contractors.id].append({"id": _id(rng), "accountName": badge,
                                    "endDate": (today - timedelta(days=300)).isoformat() + "T00:00:00Z"})
    lifecycle = {"Contractors": states("inactive"), "Interns": states("inactive")}
    return ExternalData([contractors, interns], accounts, records, identities, managed, lifecycle,
                        Settings(90), today, origin="demo")


def sample_attributes(rng: random.Random, people: list[dict]):
    """The fictional identities' department, email, employee number and lifecycle state, with the
    demo configuration, and a few of the mistakes the report finds: variants of the same department,
    a placeholder, a typo, empty values, a duplicate employee number, an invalid e-mail address, and
    contractors in a lifecycle state their profile does not have."""
    from isc_reporter.attribute_report import AttributeData
    from isc_reporter.identity_profiles import STANDARD_NAMES

    profiles, transforms = sample_profiles()
    names = sorted({m["identityAttributeName"] for p in profiles
                    for m in p["identityAttributeConfig"]["attributeTransforms"]} | {"employeeNumber"})
    definitions = {n: {"name": n, "displayName": STANDARD_NAMES.get(n) or n[0].upper() + n[1:],
                       "type": "string", "searchable": n in ("department", "email", "employeeNumber"),
                       "standard": n in STANDARD_NAMES}
                   for n in names}
    lifecycle = {pid: {s["technicalName"]: s for s in states}
                 for pid, states in sample_lifecycle().states.items()}
    docs = []
    for n, person in enumerate(people):
        doc = copy.deepcopy(person)
        profile = person["identityProfile"]["name"]
        doc["identityProfile"] = {"id": profile, "name": profile}
        attributes = doc["attributes"]
        draw = rng.random()
        if n % 41 == 7 or profile == "Contractors":
            attributes.pop("department", None)
        elif draw < 0.05:
            attributes["department"] = attributes["department"].lower()
        elif draw < 0.08:
            attributes["department"] += " "
        attributes["department"] = {12: "N/A", 23: "Finnance"}.get(n, attributes.get("department"))
        if attributes["department"] is None:
            del attributes["department"]
        if n in (30, 31):
            attributes["employeeNumber"] = "E00030"
        if n == 44:
            doc["email"] = "jonas.martin44@example"
        docs.append(doc)
    return AttributeData(["department", "email", "employeeNumber", "cloudLifecycleState"], definitions,
                         profiles, transforms, sample_policies(), sample_criteria(), docs, lifecycle,
                         origin="demo")


def sample_role_impact(rng: random.Random, people: list[dict]):
    """A disabled 'Finance Analyst' role for active Finance people or members of GRP-007, over the
    fictional identities: some already have it or its access, some lost the criteria, some requested
    it, and a few others hold all of its access."""
    from isc_reporter.role_impact import RoleData

    def grant(eid, name, source, via, privileged=False):
        return {"id": eid, "name": name, "attribute": "memberOf", "value": f"CN={name}",
                "source": {"id": source, "name": source}, "privileged": privileged, "via": [via]}

    access = [grant("e3", "GRP-003", "Active Directory", "Finance - Active Directory"),
              grant("e8", "GRP-008", "Active Directory", "Finance - Active Directory"),
              grant("e21", "GRP-021", "SAP", "Finance - SAP", privileged=True),
              grant("fin-share", "Finance reports", "Salesforce", "role")]
    criteria = {"operation": "AND", "children": [
        {"operation": "OR", "children": [
            {"operation": "EQUALS", "key": {"type": "IDENTITY", "property": "attribute.department"},
             "stringValue": "Finance"},
            {"operation": "EQUALS", "stringValue": "CN=GRP-007", "key": {
                "type": "ENTITLEMENT", "property": "attribute.memberOf", "sourceId": "Active Directory"}}]},
        {"operation": "EQUALS", "key": {"type": "IDENTITY", "property": "attribute.cloudLifecycleState"},
         "stringValue": "active"}]}
    role = {"id": "finance-analyst", "name": "Finance Analyst", "enabled": False,
            "accessProfiles": [{"id": "ap-ad", "name": "Finance - Active Directory"},
                               {"id": "ap-sap", "name": "Finance - SAP"}],
            "entitlements": [{"id": "fin-share", "name": "Finance reports"}],
            "membership": {"type": "STANDARD", "criteria": criteria}}
    granted = [{**{k: v for k, v in item.items() if k != "via"}, "type": "ENTITLEMENT"} for item in access]
    identities, assigned = [], {}
    for person in people:
        held = [{**item, "attribute": "memberOf", "value": f"CN={item['name']}",
                 "source": {"id": item["source"]["name"], "name": item["source"]["name"]}}
                for item in person["access"] if item["type"] == "ENTITLEMENT"]
        accounts = [{"accountId": a["name"], "source": {"id": a["source"]["name"],
                                                        "name": a["source"]["name"]}}
                    for a in person["accounts"]]
        finance = person["attributes"]["department"] == "Finance"
        draw = rng.random()
        if finance and draw < 0.35:
            assigned[person["id"]] = "ROLE_MEMBERSHIP"          # already has it, or lost the criteria
        elif not finance and draw < 0.03:
            assigned[person["id"]] = "ACCESS_REQUEST"
        if person["id"] in assigned or (finance and draw < 0.5) or (not finance and draw > 0.97):
            held += granted
        identities.append({**person, "access": held, "accounts": accounts})
    return RoleData(role, access, identities, assigned=assigned, query="*", origin="demo")


def sample_role_analysis(rng: random.Random, people: list[dict]):
    """The roles of the fictional tenant over its identities, for the HR source migration: roles alike or
    duplicated, a disabled one, one granting nothing, roles on values no identity has (an old job code format,
    a location that does not exist), and the new values the HR team gave for some of the departments."""
    from isc_reporter.role_analysis import RoleData

    def leaf(attribute, value, operation="EQUALS", kind="IDENTITY", source=None):
        key = {"type": kind, "property": f"attribute.{attribute}", **({"sourceId": source} if source else {})}
        return {"operation": operation, "key": key, **({"values": value} if isinstance(value, list)
                                                       else {"stringValue": value})}

    def both(*children, operation="AND"):
        return {"operation": operation, "children": list(children)}

    def role(name, criteria, *profiles, enabled=True, **extra):
        return {"id": name.lower().replace(" ", "-"), "name": name, "enabled": enabled,
                "accessProfiles": [{"type": "ACCESS_PROFILE", "id": p, "name": p} for p in profiles],
                "membership": {"type": "STANDARD", "criteria": criteria} if criteria else None, **extra}

    working = leaf("cloudLifecycleState", ["active", "joiner"])
    roles = [
        role("Finance Analyst", both(leaf("department", "Finance"), working), "Finance - Read"),
        role("Finance Reporting", both(leaf("cloudLifecycleState", ["joiner", "active"]),
                                       leaf("department", "finance")), "Finance - Reports"),
        role("IT Support", leaf("department", "IT"), "Ticketing"),
        role("Operations Support", leaf("department", "Operations"), "Ticketing"),
        role("Sales Representative", leaf("department", "Sales"), "CRM - User"),
        role("Sales Legacy", leaf("department", "Sales"), "CRM - User", enabled=False),
        role("Marketing Tools", leaf("department", "Marketing"), "Marketing Suite"),
        role("Legal Counsel", leaf("department", "Legal"), "Legal Library", "Wiki"),
        role("Legal Wiki", both(leaf("department", "Legal"), leaf("cloudLifecycleState", "active")), "Wiki"),
        role("Remote Access", leaf("location", "Remote"), "VPN"),
        role("Payroll Officers", leaf("jobCode", ["000200", "000017"]), "Payroll"),
        role("Employee Base", leaf("cloudLifecycleState", "active"), "Mail"),
        role("Intranet", leaf("cloudLifecycleState", ["inactive", "prehire"], "NOT_EQUALS"), "Intranet"),
        role("Wiki Access", both(leaf("cloudLifecycleState", ["active", "inactive", "prehire"]),
                                 leaf("department", "Interns", "NOT_EQUALS")), "Wiki"),
        role("Executive Assistant", leaf("employeeNumber", "E00042"), "Executive Calendar"),
        role("HR Onboarding", leaf("department", "HR")),                       # grants nothing
        role("HR Partner", both(leaf("department", "HR"), leaf("jobCode", "HRBP", kind="ACCOUNT",
                                                                source="hr-system"), operation="OR"),
             "HR Portal"),
        role("Regional Access", None, dimensional=True, dimensions=[
            {"id": "operations", "name": "Operations", "parentId": "regional-access",
             "accessProfiles": [{"type": "ACCESS_PROFILE", "id": "Ops Share", "name": "Ops Share"}],
             "membership": {"type": "STANDARD", "criteria": leaf("department", "Operations")}}]),
        role("Payroll Approvers", None, requestable=True,
             entitlements=[{"type": "ENTITLEMENT", "id": "payroll-approver", "name": "Payroll Approver"}]),
    ]
    identities, accounts = [], {}
    for person in people:
        doc = {key: copy.deepcopy(person[key]) for key in ("id", "name", "displayName", "identityProfile")}
        doc["attributes"] = {**person["attributes"], "location": rng.choice(["Paris", "Lyon", "Nantes"]),
                             "jobCode": rng.choice(["200", "17", "120", "149", "HRBP"])}
        identities.append(doc)
        if rng.random() < 0.9:
            accounts[person["id"]] = [{"jobCode": doc["attributes"]["jobCode"]}]
    profiles, transforms = sample_profiles()
    value_map = {("department", "finance"): ["FIN"], ("department", "it"): ["DSI"],
                 ("department", "operations"): ["DSI"], ("department", "sales"): ["COM"],
                 ("department", "marketing"): ["COM"], ("department", "hr"): ["RH"],
                 ("department", "interns"): [], ("cloudlifecyclestate", "joiner"): ["prehire"]}
    return RoleData(roles, identities, {"hr-system": accounts}, sources={"hr-system": "HR System"},
                    profiles=profiles, transforms=transforms, labels={"department": "Department"},
                    old_source="HR System", value_map=value_map, origin="demo")


def sample_attribute_values(rng: random.Random, people: list[dict]):
    """The department, job code and job name, and employee type of the fictional identities, as an HR team
    would list them before a migration: a department written in two ways, a job code with two job names and a
    job name with two codes."""
    from isc_reporter.attribute_values import ValuesData

    jobs = [("200", "Accountant"), ("17", "Developer"), ("120", "HR Officer"),
            ("149", "Sales Representative"), ("203", "Lawyer")]
    identities = []
    for n, person in enumerate(people):
        doc = {key: copy.deepcopy(person[key]) for key in ("id", "name", "displayName", "identityProfile")}
        code, job = rng.choice(jobs)
        if n % 37 == 5:
            job = "Accounting Clerk" if code == "200" else job     # one code, two names
        if n % 41 == 3:
            code, job = "018", "Developer"                         # one name, two codes
        department = person["attributes"]["department"]
        variant = department == "Finance" and n % 13 == 0                 # written another way
        doc["attributes"] = {"department": "finance " if variant else department, "jobCode": code,
                             "jobName": job, "employeeType": "Intern" if n % 9 == 0 else "Employee"}
        if n % 29 == 0:
            del doc["attributes"]["department"]
        identities.append(doc)
    return ValuesData([["department"], ["jobCode", "jobName"], ["employeeType"]],
                      {"department": "Department", "jobCode": "Job code", "jobName": "Job name",
                       "employeeType": "Employee type"}, identities, origin="demo")


def run(folder: str) -> list[str]:
    """Write every sample report into *folder*; returns the files written."""
    from isc_reporter import (
        applications,
        attribute_history,
        attribute_report,
        attribute_values,
        certification_reports,
        config_doc,
        externals,
        identity_profiles,
        leavers,
        lifecycle_report,
        mappings_html,
        onboarding,
        report_writers,
        reporting,
        role_analysis,
        role_impact,
        snapshot,
        source_doc,
        source_migration,
        source_status,
        sync_impact,
        transform_analysis,
        workflow_doc,
    )
    from isc_reporter.source_migration import Source

    rng = random.Random(7)
    now = datetime(2026, 10, 15, 12, tzinfo=timezone.utc)
    os.makedirs(folder, exist_ok=True)
    out = []
    people = identities(rng)
    search = reporting.build(
        reporting.report_type("identities"), people, query="*", expand="access", origin="demo"
    )
    out += [
        report_writers.write_xlsx(search, os.path.join(folder, "search-identities.xlsx")),
        report_writers.write_pdf(search, os.path.join(folder, "search-identities.pdf")),
    ]
    certs = campaigns(rng, now)
    out += [
        certification_reports.write_xlsx(
            certs, os.path.join(folder, "campaigns.xlsx"), "Certification campaigns"
        ),
        certification_reports.write_pdf(
            certs, os.path.join(folder, "campaigns.pdf"), "Certification campaigns"
        ),
    ]
    changes = history(rng, now, people)
    out += [
        attribute_history.write_xlsx(
            changes, os.path.join(folder, "identity-changes.xlsx"), "Identity attribute changes"
        ),
        attribute_history.write_pdf(
            changes, os.path.join(folder, "identity-changes.pdf"), "Identity attribute changes"
        ),
    ]
    profiles, transforms = sample_profiles()
    for extension, writer in (("xlsx", identity_profiles.write_xlsx), ("pdf", identity_profiles.write_pdf),
                              ("html", mappings_html.write_html)):
        path = os.path.join(folder, f"mappings.{extension}")
        writer(path, profiles, transforms, origin="demo", policies=sample_policies(),
               states=sample_lifecycle())
        out.append(path)
    documented = lifecycle_report.analyse(sample_lifecycle_report())
    base = os.path.join(folder, "lifecycle")
    out += [lifecycle_report.write_xlsx(base + ".xlsx", documented),
            lifecycle_report.write_pdf(base + ".pdf", documented),
            lifecycle_report.write_docx(base + ".docx", documented),
            lifecycle_report.write_html(base + ".html", documented)]
    states = sample_lifecycle().states
    plan = source_migration.analyse(
        [{**profile, "lifecycleStates": states.get(profile["id"], [])} for profile in profiles],
        transforms,
        Source("HR System"),
        Source("New HR", "", ["employeeId", "givenName", "surname", "hireDate", "department"]),
        {"managerId": "manager_id"},
        objects=sample_criteria(),
    )
    out.append(source_migration.write_outputs(plan, os.path.join(folder, "source-migration")))
    mappings, ignored = sync_impact.policy_mappings(sample_policies())
    accounts, synced = sync_accounts(random.Random(11), people)
    forecast = sync_impact.analyse("Active Directory", accounts, synced, mappings, ignored)
    base = os.path.join(folder, "sync-impact")
    out += [
        sync_impact.write_xlsx(base + ".xlsx", forecast, "demo"),
        sync_impact.write_pdf(base + ".pdf", forecast, "demo"),
        sync_impact.write_csv(base + ".csv", forecast),
    ]
    residual = leavers.analyse(sample_leavers(random.Random(13), people, now.date()))
    base = os.path.join(folder, "leavers")
    out += [leavers.write_xlsx(base + ".xlsx", residual), leavers.write_pdf(base + ".pdf", residual),
            leavers.write_csv(base + ".csv", residual)]
    detail = attribute_report.analyse(sample_attributes(random.Random(23), people))
    base = os.path.join(folder, "attribute")
    out.append(attribute_report.write_xlsx(base + ".xlsx", detail))
    out.append(attribute_report.write_pdf(base + ".pdf", detail))
    out.append(attribute_report.write_csv(base + ".csv", detail))
    ended = externals.analyse(sample_externals(random.Random(19), people, now.date()))
    base = os.path.join(folder, "externals")
    out += [externals.write_xlsx(base + ".xlsx", ended), externals.write_pdf(base + ".pdf", ended),
            externals.write_csv(base + ".csv", ended), externals.write_plan(base + ".plan.json", ended)]
    analysis = transform_analysis.analyse(*sample_transform_analysis(), origin="demo")
    out += transform_analysis.write_outputs(analysis, os.path.join(folder, "transform-analysis"))
    impact = role_impact.analyse(sample_role_impact(random.Random(17), people))
    base = os.path.join(folder, "role-impact")
    out += [role_impact.write_xlsx(base + ".xlsx", impact), role_impact.write_pdf(base + ".pdf", impact),
            role_impact.write_csv(base + ".csv", impact)]
    analysed = role_analysis.analyse(sample_role_analysis(random.Random(29), people))
    out += role_analysis.write_outputs(analysed, os.path.join(folder, "role-analysis"), ("xlsx", "pdf"))
    listed = attribute_values.analyse(sample_attribute_values(random.Random(31), people))
    out += attribute_values.write_outputs(listed, os.path.join(folder, "attribute-values"),
                                          ("xlsx", "pdf", "csv"))
    status = source_status.analyse(sample_sources(now))
    base = os.path.join(folder, "sources")
    out += [source_status.write_xlsx(base + ".xlsx", status), source_status.write_pdf(base + ".pdf", status),
            source_status.write_csv(base + ".csv", status)]
    documented = source_doc.analyse(sample_source_doc())
    base = os.path.join(folder, "source-doc")
    out += [writer(base + extension, documented) for extension, writer in (
        (".xlsx", source_doc.write_xlsx), (".pdf", source_doc.write_pdf), (".docx", source_doc.write_docx),
        (".html", source_doc.write_html))]
    documented = workflow_doc.analyse(sample_workflow_doc())
    base = os.path.join(folder, "workflow-doc")
    out += [writer(base + extension, documented) for extension, writer in (
        (".xlsx", workflow_doc.write_xlsx), (".pdf", workflow_doc.write_pdf),
        (".docx", workflow_doc.write_docx), (".html", workflow_doc.write_html))]
    out.append(config_doc.write_html(os.path.join(folder, "configuration.html"), sample_config_doc()))
    listed = applications.build(sample_applications(), origin="demo")
    base = os.path.join(folder, "applications")
    out += [report_writers.write_xlsx(listed, base + ".xlsx"),
            report_writers.write_pdf(listed, base + ".pdf"),
            *report_writers.write_csv(listed, base + ".csv")]
    sources, apps = sample_onboarding(now)
    current, previous = onboarding.periods(today=now.date())
    onboarded = onboarding.analyse(onboarding.OnboardingData(sources, apps, current, previous))
    base = os.path.join(folder, "onboarding")
    out += [onboarding.write_xlsx(base + ".xlsx", onboarded), onboarding.write_pdf(base + ".pdf", onboarded),
            *onboarding.write_csv(base, onboarded)]
    taken = snapshot.write(sample_snapshot(), os.path.join(folder, "snapshot"), now=now)
    out.append(os.path.join(taken.folder, snapshot.MANIFEST))
    return out
