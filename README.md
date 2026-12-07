# isc-reporter

[![PyPI](https://img.shields.io/pypi/v/isc-reporter)](https://pypi.org/project/isc-reporter/)
[![Python](https://img.shields.io/pypi/pyversions/isc-reporter)](https://pypi.org/project/isc-reporter/)
[![CI](https://github.com/NDIAYE-baoussou/isc-reporter/actions/workflows/ci.yml/badge.svg)](https://github.com/NDIAYE-baoussou/isc-reporter/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/NDIAYE-baoussou/isc-reporter/blob/main/LICENSE)

Reports and change-impact analysis for **SailPoint Identity Security Cloud (ISC)**, from the
command line. `isc-reporter` turns what your tenant holds into Excel dashboards (KPI tiles, native
charts, filterable tables), PDF and CSV files people can read, and shows what a configuration
change would do before you make it. It only reads from the tenant. The one exception is
`iscr-clean`, a separate command that deletes the accounts of externals who left, from a plan you
have reviewed.

![Certification campaign dashboard](https://raw.githubusercontent.com/NDIAYE-baoussou/isc-reporter/main/docs/images/campaigns.png)

> isc-reporter is a community project. It is not affiliated with, endorsed or supported by
> SailPoint Technologies. SailPoint and Identity Security Cloud are trademarks of SailPoint
> Technologies, Inc.

## What it helps with

- **See what ISC holds.** Identities with their roles, access profiles, entitlements and accounts
  on one line each, certification progress and reviewer workload, attribute changes with their old
  and new values, the status of every source and how ISC provisions it. *For IAM operations,
  managers and auditors.*
- **Understand the configuration.** How every identity attribute is computed, in plain words,
  where else it is used (transforms, provisioning policies), how the named transforms depend on
  each other, a map of the lifecycle states of each identity profile with what moves an identity
  from one to another, the documentation of every source with where its data comes from and goes,
  the documentation of every workflow with a map of its steps in plain words, what is broken, risky
  or repeated in the transforms with optimized drafts, and checks for likely mistakes. *For ISC
  engineers and architects.*
- **Change safely.** Before replacing a source, enabling attribute synchronization or enabling a
  role, see what would be impacted, updated or provisioned, with draft JSON to review. Before an HR
  migration, see every attribute value the roles depend on, let the HR team give the new ones, and
  find the roles to merge or delete. *For implementation teams, consultants and HR teams.*
- **Clean up, carefully.** Contractors, interns and other externals whose end date passed long ago:
  which accounts can be deleted, with their identity, and what that leaves behind (accounts left
  uncorrelated on other sources, owned objects, people they manage). The deletion is a separate
  command, from a plan you review. *For IAM operations.*
- **Keep audit evidence.** Every certification decision with its reviewer comment, attribute
  change history, the query behind each report, and snapshots of the configuration whose history
  shows what changed and when, in files you can archive. *For audit and compliance.*

## Commands

| Command | What you get | Output | Maturity |
| --- | --- | --- | --- |
| `search` | Any search (identities, access profiles, roles, entitlements, events, account activities, workflows) with **one line per object**: an identity's roles, access profiles, entitlements and accounts are consolidated instead of repeated on many lines. | xlsx, pdf, csv | Beta |
| `applications` | The applications (the source apps of the Applications page and the Request Center) **with the fields you choose**: owner, account source, Request Center and access request settings, access profiles, and any field the tenant returns (`--list-fields` lists them); one line per application, or one per access profile with `--expand access-profiles`. | xlsx, pdf, csv | Experimental |
| `campaigns` | Certification campaign dashboard: progress, approved / revoked / pending decisions by access type, reviewer workload, overdue certifications, and every reviewed item for audit evidence. | xlsx, pdf | Beta |
| `changes` | Identity attribute changes **with old and new values** over a period (e.g. department and manager changes of the last 30 days), which ISC search cannot show. | xlsx, pdf, csv | Beta |
| `sources` | Status and capabilities of every source: health and virtual appliance cluster, **how ISC provisions it** (its connector, a service desk integration or manual work items), features (provisioning, enable / disable, passwords, unlock...), provisioning policies, account correlation, attribute synchronization, aggregation schedule and last aggregation, accounts and uncorrelated accounts, with checks. | xlsx, pdf, csv | Experimental |
| `onboarding` | **For management**: the **applications onboarded over a period** (their production connected; by default the last 12 months), per month (or week, quarter, year), **compared with the same period before**, those in progress (test environments only) and the environments connected, read from the source names (`Cegid - QAL` is the QAL environment of Cegid), and what ISC does for them: how it manages their accounts (automatically, by service desk tickets or by hand), what it does (account creation, enable / disable, passwords...), whether users can request them. Alias `kpi`. | xlsx, pdf, csv | Experimental |
| `source-doc` | Documentation of the sources: what each one is and how it is connected, its account schema (what reads and writes each attribute), **the identity attributes it feeds and what ISC writes to it** (each provisioning policy field in plain words, with where its value comes from), correlation, what the lifecycle states do to its accounts, its access profiles, and **everything that depends on it**; a **map of all the sources** (who creates and feeds the identities, where ISC writes) and the **data flow of each source**; with checks. | xlsx, pdf, docx (Word), interactive html | Experimental |
| `workflow-doc` | Documentation of the workflows: what starts each one (its event and filter, schedule or API call, in words), **a flow map of its steps** from the trigger to the end, each step in plain words with its inputs (`$.getIdentity.attributes.department` reads *attributes.department of step 'Get Identity'*), the data it reads, **what it changes or sends** (accounts, access, emails, calls to other systems, forms), **the objects it names and whether they exist**, its recent runs; a **map of all the workflows** (what starts them, what they act on); with checks. Secrets are never shown. | xlsx, pdf, docx (Word), interactive html | Experimental |
| `doc` | **All the configuration in one interactive page, for the engineers**: sources, identity attribute mappings and transforms, lifecycle states and roles, workflows, each in a tab; an overview with every point to check; **one search across everything**; links from one area to another (a workflow that names a source opens it), and Back. One HTML file that works offline. | interactive html | Experimental |
| `mappings` | How every identity attribute is built, profile by profile: source, account attribute, transforms, a plain-language explanation, where else the attribute is used, and checks for likely mistakes; how the named transforms depend on each other, as trees and as an interactive map; what each lifecycle state provisions, source by source. | xlsx, pdf, interactive html | Beta |
| `lifecycle` | Documentation of the lifecycle states of each identity profile: **a map of the states with the condition of every transition** (*HR.endDate is reached*, *HR.status becomes 'LEAVE'*), read from the `cloudLifecycleState` mapping; the mapping as ordered rules; what each state does (accounts, access profiles, notifications); **everything that uses the states**: workflows that run on a change of state or set one, role and dimension criteria, segments, identity attributes, transforms, provisioning policies, connector rules; with checks. | xlsx, pdf, docx (Word), interactive html | Experimental |
| `attribute` | A detailed report on one identity attribute or a list of them (`iscr attribute department endDate`): how each identity profile computes it (source, transforms, plain explanation, transform tree), **everything that uses it** (other mappings, transforms, provisioning policies, role and dimension criteria, segments, correlation, workflows), and **the quality of its values** over the identities: fill rate by profile, distinct values, variants of the same value, placeholders, rare values, duplicates, dates that cannot be read, invalid e-mail addresses, values that are not a lifecycle state. | xlsx, pdf, csv | Experimental |
| `transforms` | Transform analysis: what is broken (missing or looping transforms), risky (lookup without default, identity attributes read in profile mappings), repeated (duplicates, same logic for other inputs, copies, blocks in several places), unused, too complex or recomputed every night for nothing, following SailPoint's transform guidance, with **optimized JSON drafts** of the changes that give the same result, and an **optimization plan for the whole tenant**: named transforms before and after, transform steps per identity profile. | xlsx, pdf, JSON drafts | Experimental |
| `migration` | Impact of replacing a source (a new HR system, or any other), even when the new one is not chosen yet: everything that depends on it, with what to do for each object. Identity profiles, identity attributes, transforms and mappings before / after, roles, access profiles, SoD policies, lifecycle states, correlation, provisioning policies, segments, workflows, connector rules and password policies, with draft JSON once the new source is known. | xlsx, pdf, csv, JSON drafts | Beta |
| `analyze-before-sync` | Forecast of the updates ISC could send to a target system if attribute synchronization is enabled on a source: values added, changed or cleared, per attribute and per account. | xlsx, pdf, csv | Experimental |
| `leavers` | Identities in a leaver lifecycle state that still have enabled accounts, and for each account whether the lifecycle state should have disabled it (a failure to fix) or does not cover it (a configuration gap). | xlsx, pdf, csv | Beta |
| `externals` | Externals who left: accounts of non-employee and delimited file sources whose end date, and their identity's, is at least N days past. Each is *to delete*, *to review* (with the reasons) or *left recently*, with what the deletion leaves behind: accounts left uncorrelated on other sources, owned objects, people managed. A plan lists those to delete with `iscr-clean`. | xlsx, pdf, csv, JSON plan | Experimental |
| `role-impact` | Before enabling a role: the identities its membership criteria select, the entitlements ISC would provision to them and the accounts it would create, who would lose the role, and who already holds its access without matching. Works on a draft role with new criteria too. | xlsx, pdf, csv | Experimental |
| `attribute-values` | **The values the identities have today**, for any identity attribute or combination of attributes (`jobCode+jobName`), over every identity or those a search query selects (`--query 'attributes.employeeType:"Intern"'`): how many identities have each value, in which identity profiles, examples, and **what to check before a mapping** (one value written in several ways, a job code with two job names). CSV templates with a *New value* column for the HR team; `value-mapping.csv` is the file `role-analysis --value-map` reads. Alias `values`. | xlsx, pdf, csv | Experimental |
| `role-analysis` | **The role criteria, for an HR source migration and to have fewer roles**: each identity attribute and value the roles select on (*department 'Finance': used by 12 roles, held by 85 identities*), the values no identity has (an old value, or another format: *'000200' ... identities have '200'*), a `value-mapping.csv` for the HR team to give the new values, then the criteria rewritten with them as JSON to apply, and **the roles to merge or delete** (same criteria, same access, same identities, disabled, granting nothing, selecting nobody, covered by another role) with how many roles fewer. Alias `roles`. | xlsx, pdf, csv, JSON drafts | Experimental |
| `snapshot` | Configuration snapshot: transforms, identity profiles with their lifecycle states, identity attributes, sources with their schemas, provisioning policies and correlation, roles, access profiles, segments, connector rules, workflows, SoD policies, governance groups and password policies, **one JSON file per object**, secrets redacted. Taken again into the same folder, only what changed in the tenant changes: keep it under git for the history of the configuration. Reports run on it with `--from`. | JSON files | Experimental |
| `demo` | Every report above, built from fictional data, without a tenant. | all of the above | |
| `env` | Tenant environments: one per tenant (dev, sandbox, prod), switched with `env use` or `--env`; the client secret is kept in the credential store of the computer, never in a file. See [Configuration](#configuration). | | Beta |
| `iscr-clean externals` | **A separate command, the only one that changes the tenant.** It deletes the accounts of a plan of `externals`: each is checked again first, and nothing is deleted without `--apply` and a typed confirmation. See [Externals who left](#externals-who-left). | audit csv, backup | Experimental |

**Beta**: documented and covered by automated tests; needs validation on more real tenants.
**Experimental**: new; its results rest on assumptions still to be confirmed on real tenants, and
may change. A command becomes **Stable** once it has been used on several real tenants without
open issues.

The interactive pages of `mappings`, `lifecycle`, `source-doc` and `workflow-doc` work in any
browser, without internet access, and read the same way. A summary bar at the top counts the
warnings, the information and what is shown; a click on a count opens what it counts, and in
`mappings` it narrows the list to the transforms not found, not used or in a circular dependency.
The checks can be narrowed to the warnings. Warnings, statuses (enabled, disabled, not found) and
severities are coloured pills; the details panel is in sections (overview, logic, relationships,
points to check); long cells fold behind *Show all*; JSON definitions have a *Copy* button.

## Quick start

You need Python 3.10 or later.

1. **Install**

   ```bash
   python -m pip install isc-reporter
   ```

2. **Try it without a tenant.** This writes every report, built from fictional data, to
   `outputs/demo/`:

   ```bash
   isc-reporter demo
   ```

3. **Connect to your tenant.** Create a
   [personal access token](https://documentation.sailpoint.com/saas/help/common/api_keys.html)
   with [the permissions of the commands you will use](https://github.com/NDIAYE-baoussou/isc-reporter/blob/main/docs/permissions.md),
   then save it as an environment. The client secret is asked for, not shown, and kept in the
   credential store of your computer (Windows Credential Manager, macOS Keychain), never in a file:

   ```bash
   isc-reporter env add prod --url https://<tenant>.api.identitynow.com --client-id <client id>
   ```

4. **Run a first report**

   ```bash
   isc-reporter search identities
   ```

`iscr` is a short name for the same command: `iscr demo` works too. If the command is not found, or
is blocked by an application control policy (common on managed Windows computers), run it through
Python instead: `python -m iscr demo` (`py -m iscr demo` on Windows). The same goes for
`iscr-clean`: `python -m isc_reporter.clean`.

## Configuration

### Environments: one per tenant

```bash
isc-reporter env add sandbox --url https://acme-sb.api.identitynow.com --client-id <id>   # secret asked for
isc-reporter env add prod --url https://acme.api.identitynow.com --client-id <id> --use
isc-reporter env list                     # * marks the current one
isc-reporter env use sandbox              # commands now run on the sandbox
isc-reporter mappings --env prod          # one command on another tenant
isc-reporter env test prod                # check that it connects
isc-reporter env remove sandbox
```

An environment keeps the tenant URL and the client ID in `environments.json`, in your user profile
(`%APPDATA%\isc-reporter` on Windows), and the client secret in the credential store of the
computer: Windows Credential Manager, the macOS Keychain or the Secret Service on Linux. The secret
is never written to a file or shown, and `env add` checks it against the tenant before saving it.
For scripts, `--secret-stdin` reads it from standard input instead of asking for it.

Credentials are taken from the first of:

1. `--env NAME`, or the `ISCR_ENV` variable;
2. the `SAIL_BASE_URL`, `SAIL_CLIENT_ID` and `SAIL_CLIENT_SECRET` environment variables
   (`SAILPOINT_*` also work), for pipelines and computers without a credential store;
3. the current environment (`env use`).

The log says which one was used (`Connected to https://... (environment 'prod')`).

**From config.json.** A `config.json` holds the client secret in clear text, where it is easy to
forget, copy or share. It is still read, with a warning, when nothing above applies (and `--config`
still names one), but this will be removed. Move it into an environment and delete it in one go:

```bash
isc-reporter env import config.json --name prod --delete
```

Every command writes its reports to `outputs/` (change with `--output-dir`, or name the file with
`-o`) and its log to `logs/` (`--log-dir ""` turns it off), and accepts `--format` (`xlsx`, `pdf`,
`csv` where it makes sense, and `html` for `mappings`). `isc-reporter <command> --help` lists every
option.

## Safety, permissions and privacy

- **Read-only.** `iscr` (`isc-reporter`) only reads from your tenant: it never creates, changes or
  deletes anything. `migration` and `transforms` write draft JSON to local files for you to review,
  `analyze-before-sync` forecasts updates without sending any, `role-impact` evaluates a role's
  criteria without assigning it, `snapshot` saves the configuration without restoring anything, and
  `externals` writes a plan without deleting anything.
- **Deleting is separate.** `iscr-clean` is the only command that changes a tenant, and only to
  delete what a reviewed plan of `externals` lists. It needs `--env` (never the current environment
  by default), refuses a plan of another tenant or older than 7 days, checks every account again,
  deletes nothing without `--apply` and a typed confirmation, saves a backup first, and writes
  every call to an audit file. Give it its own environment and token, the only one with delete
  rights; the token of `iscr` can stay read-only.
- **Offline where it can be.** `demo`, `mappings --from`, `lifecycle --from`, `source-doc --from`,
  `workflow-doc --from`, `doc --from`, `transforms --from` and `migration --from` use fictional data, exported
  JSON files or a snapshot, and never connect.
- **Least privilege.** [docs/permissions.md](https://github.com/NDIAYE-baoussou/isc-reporter/blob/main/docs/permissions.md)
  lists the endpoints, scopes and user levels each command needs, so the token can have no more
  than that.
- **Credentials.** The client secret of an environment is kept in the credential store of the
  computer, never in a file; pipelines can use environment variables. isc-reporter never writes
  credentials to its logs or reports, and warns when it reads a `config.json`. Snapshots replace
  the secrets of the configuration (passwords, tokens, client secrets, encrypted connector
  attributes) by `(redacted)`.
- **Personal data.** Reports contain names, emails and access. `.gitignore` keeps `outputs/`,
  `logs/`, spreadsheets and PDFs out of version control; handle reports under your organisation's
  data protection rules, and never attach real reports to public issues.
- **Load on the tenant.** Searches are paged past the 10,000-result limit, and throttled calls are
  retried after the delay ISC asks for. Commands that make one call per identity or certification
  have options to narrow them: see
  [load on the tenant](https://github.com/NDIAYE-baoussou/isc-reporter/blob/main/docs/permissions.md#load-on-the-tenant).

## Command reference

### Search reports

![Identities report](https://raw.githubusercontent.com/NDIAYE-baoussou/isc-reporter/main/docs/images/search.png)

```bash
isc-reporter types                                        # available report types
isc-reporter search identities
isc-reporter search identities -q "attributes.department:Finance" --expand access
isc-reporter search entitlements -q "privileged:true" --format xlsx csv
isc-reporter search events -q "status:FAILED AND created:[now-7d TO now]"
isc-reporter search identities --columns displayName,email,attributes.location --group-by attributes.location
```

| Type                   | One line per       | Consolidated into the line                                    | `--expand` (one line per item)   |
| ---------------------- | ------------------ | ------------------------------------------------------------- | ---------------------------------- |
| `identities`         | identity           | roles, access profiles, entitlements, accounts (list + count) | `access`, `accounts`, `apps` |
| `access-profiles`    | access profile     | entitlements                                                  | `entitlements`                   |
| `roles`              | role               | access profiles, entitlements                                 | `access-profiles`                |
| `entitlements`       | entitlement        |                                                               |                                    |
| `events`             | event              |                                                               |                                    |
| `account-activities` | activity           | account requests                                              | `account-requests`               |
| `workflows`          | workflow execution |                                                               |                                    |

The workbook has a *Summary* (key figures and a chart per breakdown), the *Data* as an Excel
table, a *Detail* sheet with `--expand`, and the *Query* used. Any other search index works too,
with columns chosen automatically or with `--columns`. Reports can be saved as JSON and shared:
see [`examples/reports/`](https://github.com/NDIAYE-baoussou/isc-reporter/tree/main/examples/reports)
and `--definition`.

### Applications

```bash
isc-reporter applications                                  # the default columns
isc-reporter applications --list-fields                    # every field that can be chosen
isc-reporter applications --columns name,owner.name,accountSource.name,accessProfileCount --format csv
isc-reporter applications --name "SAP*" --expand access-profiles
isc-reporter applications --filter 'enabled eq true' --group-by owner.name
```

The applications of the tenant (`apps` works too), one line each. `--columns` chooses the fields, in
their order: those of the application (`name`, `description`, `enabled`, `appCenterEnabled`,
`provisionRequestEnabled`, `matchAllAccounts`, `owner.name`, `accountSource.name`, `created`,
`modified`, `id`...), those of its access profiles (`accessProfileCount`, `accessProfiles.name`,
`accessProfiles.sourceName`), and any other field the tenant returns: `--list-fields` prints them all
with the header of their column. A known field gets a readable header (*Owner*, *In the Request
Center*), another one its path in words (*Account source type*).

The access profiles of an application take one call each, and are read only when a column, a breakdown
or `--expand access-profiles` (one line per access profile: its source, whether it is requestable or
disabled, its entitlements) needs them. `--name` keeps the applications whose name matches (`*` and `?`
as wildcards, repeatable), `--filter` is passed to the API (`name sw "SAP"`, `enabled eq true`,
`owner.id eq "..."`), and `--group-by` chooses the breakdowns of the summary. The workbook has a
*Summary* (applications disabled, not in the Request Center, without owner, and charts), the *Data*,
the *Detail* with `--expand`, and the *Query*.

### Certification campaigns

```bash
isc-reporter campaigns                                    # every campaign
isc-reporter campaigns --status ACTIVE
isc-reporter campaigns --since 2026-01-01 --items         # with every reviewed access item
isc-reporter campaigns --campaign "Q3 Manager Certification" --format pdf
```

Sheets: *Dashboard*, *Campaigns* (progress bars, revocation rate, days left), *Certifications*
(one per reviewer), *Reviewers* (workload, most pending first), with `--items` *Identities*
(access grouped by decision) and *Decisions* (every item with its reviewer comment), and
*Filters*. Overdue items are shown in red. Role composition campaigns are listed with their
progress but have no reviewer detail (their reviews are not identity certifications).

### Identity attribute changes

![Identity attribute changes](https://raw.githubusercontent.com/NDIAYE-baoussou/isc-reporter/main/docs/images/changes.png)

```bash
isc-reporter changes --attributes department,manager --days 30 --format xlsx pdf csv
isc-reporter changes --since 2026-10-01 -q "attributes.cloudLifecycleState:active"
isc-reporter changes --exclude someDailyAttribute
```

ISC search does not keep previous attribute values, so this report finds the identities modified
in the period and reads their history. *By identity* gives one line per identity with
`Old <attribute>` / `New <attribute>` columns; *Changes* lists every change. Manager ids are
shown as names. Attributes that change on most days (typically computed from today's date by a
transform) are flagged, as they fire an attribute change event every day. One history call is
made per modified identity: narrow large tenants with `--query` or `--max-identities`.

### Onboarding KPIs for management

```bash
isc-reporter onboarding                                  # the last 12 months, per month
isc-reporter kpi --months 6 --by week
isc-reporter kpi --since 2026-01-01 --until 2026-03-31 --by month --title "Q1 onboarding"
isc-reporter kpi --by quarter --format pdf
isc-reporter kpi --mapping applications.csv              # sources named otherwise
```

Management knows **applications**, not sources: the report counts applications and their
**environments**. ISC connects to each environment of an application through a source, and the
environment is at the end of its name:

| Name in ISC | Application | Environment |
|---|---|---|
| `Cegid - QAL` | Cegid | QAL |
| `Cegid - DEV` | Cegid | DEV |
| `Cegid User` | Cegid | Production: no ` - <environment>` at the end, and its name starts with Cegid |
| `SAP` / `SAP - QAL` | SAP | Production / QAL |
| `SAP Concur` | SAP Concur | Production (a production named exactly `SAP` exists) |

A name ending with `- PROD`, `- PRD` or `- Production` is a production too. An application is
**onboarded** when its production is connected (the day of its first production source), **in
progress** while only its test environments are. The period is compared with the same one before: by
default the last 12 months, the current one included, compared with the same days twelve months
earlier; with `--since`, compared with as many days just before.

The dashboard shows the applications onboarded (and the change), how many are in production and in
progress, the environments connected (production and test), how many onboarded applications ISC
manages automatically, how many users can request in the Request Center and how many have a
connection error, with charts: what was onboarded each month (`--by week`, `quarter` or `year`), how
their accounts are managed (**Automatic** by the connector, **Service desk** tickets, **Manual** tasks
for the owner, or **Identity source** such as HR), what ISC does for them (account creation and
changes, enable / disable, passwords, unlock, group creation, sign-in to ISC) and the environments
connected.

The workbook adds the *Indicators* (each figure for the period and the one before, and the change),
the count *per month*, the *Applications onboarded* (since when, environments, accounts, what ISC does,
whether users can request them and how many access profiles, status, owner, their names in ISC and in
the Request Center), the *Applications in progress* and the *Environments connected* (each source
created in the period, with its application, environment, connector, features and owner). The CSV files
are the count per period, the applications onboarded, those in progress and the environments.

**Sources named otherwise**: `--mapping` takes a CSV file with the columns *Name in ISC*,
*Application* and *Environment* (an empty cell keeps what the name says). The easiest is to copy
`onboarding-environments.csv`, correct the application or environment of a few lines, keep only those,
and pass it to the next run:

```csv
Name in ISC;Application;Environment
CGD Paie;Cegid;Production
Badge Readers - Test;Badge System;QAL
```

It reads the sources, the clusters and the service desk integrations (a few calls), the applications
of the Request Center, and the access profiles of those created in the period or on a source created in
the period (one call each, `--no-access-profiles` to skip them). Counts are of the sources that exist
today, by their creation date: those created then deleted are not seen. Without the right to read the
Request Center, the report is written without it.

### Source status and capabilities

```bash
isc-reporter sources
isc-reporter sources --source "Active Directory" --source "SAP*"
isc-reporter sources --quick                       # the source list only: one call
```

One line per source: type and connector, direct or file connection, authoritative or not,
**health** (its status and the date of the last health check) and the status of its virtual
appliance cluster. **How ISC provisions it**: through its connector (the PROVISIONING feature), a
service desk integration (tickets), manual work items for the source owner, or not at all for an
authoritative source it only reads; whether it can enable and disable accounts, change passwords
and unlock accounts. Then its features, provisioning policies (CREATE, UPDATE...), before
provisioning rule, account and manager correlation, attribute synchronization, aggregation
schedule, last account aggregation and its result, accounts and uncorrelated accounts, delete
threshold and owner.

The checks flag a source or cluster in error, a failed last aggregation, a source not aggregated
for more than `--stale-days` days (7 by default) or without a schedule, no account correlation,
uncorrelated accounts, a delete threshold of 50% or more (a warning on an authoritative source),
and a source that can provision without an account create policy. Sheets: *Dashboard*, *Checks*,
*Sources*, *Features* (one column per connector feature), *Provisioning policies* (with their
fields), *Attribute sync* (each identity attribute, the account attribute it goes to, and whether
it is synchronised), *Clusters* and *Settings*. The CSV holds the *Sources* sheet.

The details of each source take about seven calls per source; `--quick` reads only the source
list. What the token may not read is listed in *Settings*, and the rest of the report is still
produced. The connection settings of the sources, where their credentials are kept, are left out
of the report.

### Source documentation

```bash
isc-reporter source-doc                                  # every source
isc-reporter source-doc --source "Active Directory" --source "SAP*"
isc-reporter source-doc --from config-history/prod       # offline, from a snapshot or exported JSON
```

The documentation of the sources, rebuilt from the configuration, to keep or hand over. It reads
only; `--format` chooses the files (`xlsx pdf docx html` by default). Where `sources` says how each
source is doing, `source-doc` says what each source is for and how the data moves.

- **The source landscape.** One map of the tenant: on the left, the sources that create identities
  (authoritative) or feed their attributes; in the middle, the identity profiles; on the right, the
  sources ISC writes to. Each numbered arrow is a flow, explained in a table: *creates the
  identities; feeds 8: department, email...*, *writes 3 account attributes (CREATE, UPDATE);
  lifecycle: Enable (active), Disable (inactive)*. The workbook shows it as a matrix (*Source map*):
  sources in lines, identity profiles in columns.
- **The data flow of each source.** On its left, the identity attributes ISC writes to it and the
  sources they come from; on its right, the identity attributes it feeds (and the correlation key)
  and the sources they are written to next.
- **For each source**: its identity card (connector, connection, how ISC changes its accounts,
  features, cluster, owner, schedule, accounts, health); its **account schema**, each attribute
  with what reads it, what writes it and the correlation; the **identity attributes it feeds**,
  profile by profile, in plain words; **what ISC writes to it**, each field of its provisioning
  policies in plain words with the identity attributes it reads and where they come from, and the
  attribute synchronization; its **correlation**; what each **lifecycle state** does to its
  accounts (an action on all sources counts for the sources that are not authoritative); its
  **access profiles**, their entitlements and what grants them.
- **What depends on it**: identity profiles, transforms, the provisioning policies of other sources
  that read its accounts, role and dimension criteria and the roles that grant its access, access
  profiles, SoD policies on its entitlements, lifecycle states, workflows and connector rules that
  name it, rules it runs, password policies and service desk integrations.
- **Checks**: those of `sources` (health, aggregation, correlation, delete threshold, create
  policy), and an attribute used but not in the schema, a correlation or a field on an identity
  attribute no profile computes, a field that writes back what the source feeds, an authoritative
  source without identity profile, accounts no lifecycle state disables, and account attributes
  neither read nor written.

Sheets: *Dashboard*, *Source map*, *Sources*, *Schema*, *Data in*, *Data out*, *Correlation*,
*Attribute sync*, *Lifecycle*, *Access*, *Used by*, *Flows*, *Checks* and *Settings*. The PDF and
`source-doc.docx` have the landscape, then a chapter per source with its data flow; in
`source-doc.html`, click a source on a map to open it, or a box to light up its flows. With
`--from`, the live status (health, accounts, aggregations, attribute synchronization) is not
available: the rest of the documentation is the same.

`source-doc.docx` says each fact once: an *At a glance* box of the figures on its first page, and in
each chapter a summary (*SAP is a system ISC changes through its connector. ISC writes 5 account
attributes to it...*), a box naming what needs a review, a short identity card (role, connector, how ISC
changes its accounts, owner, health, accounts), the data flow, what it feeds and what ISC writes to it,
the correlation in words (*an account belongs to the identity whose uid is the same as its
employeeID*), the lifecycle states that act on it, its access, what depends on it (one line per type)
and the points to check. The rest of the identity card, the account schema, the correlation as
configured and the identifiers are in the Excel file; the PDF has the same short identity card.

### Workflow documentation

```bash
isc-reporter workflow-doc                                # every workflow
isc-reporter workflow-doc --workflow "Leaver*" --workflow "Mover*"
isc-reporter workflow-doc --from config-history/prod     # offline, from a snapshot or exported JSON
```

The documentation of the workflows, rebuilt from their configuration, to keep, review or hand over.
It reads only; `--format` chooses the files (`xlsx pdf docx html` by default).

- **The workflow landscape.** One map of the tenant: on the left, what starts the workflows (each
  event, a schedule, a call to their API); in the middle, the workflows (dashed: disabled); on the
  right, what they act on: the accounts of each source, access, identities, emails, each other
  system they call, forms and approvals. Each numbered arrow says what the workflow does there.
- **The flow of each workflow**, from top to bottom: its trigger, then its steps in order, with
  the branches of its conditions numbered and explained (*attributes.department of step 'Get
  Identity' is 'Finance'*, *otherwise*), the steps of its loops after *for each item*, the steps
  nothing leads to dashed, and a step that does not exist in pink.
- **For each workflow**: its card (owner, enabled, runs and failures, last run, created and
  modified), **what starts it** (the event in the words the tenant gives it, its filter in words,
  its schedule or its OAuth client), **each step** in the order of the flow with what it does, its
  inputs in words and what comes next, **the data it reads**, **what it changes or sends**, **the
  objects it names** (sources, identity attributes, lifecycle states, roles, access profiles,
  forms, governance groups, identities) with whether they exist, its recent runs, and its JSON
  definition in the page.
- **Checks**: a step that does not exist or that nothing leads to, a condition without a default
  branch, a step after which nothing comes, a trigger on every change of every identity attribute
  without a filter, a call in clear text (`http://`) or without authentication, a secret in a URL,
  an object it names that does not exist, a workflow that fails often or whose last run failed,
  that never ran, without owner, or disabled.
- **Secrets are never shown**: passwords, tokens, client secrets, authorization and key headers,
  and keys in URLs are hidden before anything is written, in every file; the report says how many.

Sheets: *Dashboard*, *Workflows*, *Steps*, *Branches*, *Reads*, *Acts on*, *Depends on*, *Runs*,
*Flows*, *Checks* and *Settings*. The PDF and `workflow-doc.docx` have the landscape, then a
chapter per workflow with its flow; in `workflow-doc.html`, click a workflow on the landscape to
open it, a step for its inputs, or a line of the *Steps* tab. On a tenant, actions and triggers are
named as in its workflow library; with `--from`, they are named from their ids, and the runs are
not available.

`workflow-doc.docx` puts plain words first, as `source-doc.docx` does: an *At a glance* box, and in
each chapter a summary (*This workflow runs when this happens: Identity Attributes Changed, only when
lifecycle state changes to 'terminated'. It has 4 steps. It changes accounts on Active Directory and
calls servicenow.example.com.*), what needs a review, then the steps as what each one does. The
inputs of the steps, the filter of the trigger as written and the identifiers are its *Technical
details*, last.

### All the configuration in one page

```bash
isc-reporter doc                                         # every area, from the tenant
isc-reporter doc --from config-history/prod              # offline, from a snapshot or exported JSON
isc-reporter doc --only sources workflows -o review.html
```

One HTML file for the engineers who build and run the tenant, to review its configuration and move
around it. It works in any browser, without internet access, and changes nothing.

- **The areas**, each in a tab: *Sources* (the page of `source-doc`), *Mappings and transforms* (the
  page of `mappings`), *Lifecycle states and roles* (the page of `lifecycle`) and *Workflows* (the page
  of `workflow-doc`), with all they show.
- **The overview**: what each area holds and how many warnings it has, and every point to check of the
  tenant in one table, narrowed by area or severity; a line opens what it is about (the source, the
  step of the workflow, the lifecycle state, the identity attribute).
- **One search** across everything: sources, identity attributes (by profile), named transforms,
  identity profiles, lifecycle states, roles on the states, workflows. Press `/`, type, then Enter or
  click.
- **Links between the areas**: what a source is used by (workflows, transforms, roles, lifecycle
  states, identity attributes), what a workflow names (sources, lifecycle states, other workflows), what
  uses a lifecycle state (workflows, transforms, provisioning policies) open where they are documented.
  A name that no area documents is not a link. *Back* returns to where you were.

On a tenant, each area is read as its report reads it; an area that cannot be read (a scope missing
from the token, for example) is left out with the reason, and the others are still written. On a large
tenant, a snapshot read with `--from` is quicker: it is read once for all the areas, but holds neither
the live status of the sources nor the runs of the workflows.

**Shared in Teams, SharePoint or OneDrive**: their previews show an HTML file without running its
script, so the areas, the links and the search do not work there. The page then says so, and shows the
summary of each area and every point to check. To browse it, download the file (*Download* in Teams)
and open it in Edge, Chrome or Firefox. The interactive pages of `source-doc`, `mappings`, `lifecycle`
and `workflow-doc` say so too; their Word, PDF and Excel versions read in the previews as they are.

### Identity attribute mappings

![Identity attribute mappings](https://raw.githubusercontent.com/NDIAYE-baoussou/isc-reporter/main/docs/images/profiles.png)

```bash
isc-reporter mappings
isc-reporter mappings --profile Employees --profile Contractors
isc-reporter mappings --from exports/            # offline, from exported JSON
```

(`identity-profiles` and `profiles`, its former names, still work with a warning.)

One sheet per profile with, for every identity attribute, the mapping kind, a plain-language
explanation (*"Value of 'hireDate' from HR System, converted by the transform 'Date to ISO8601'
(changes a date format)"*), sources, transforms and the definition. Also: a matrix comparing
profiles, attribute coverage, the transforms used, and checks: required or common attributes not
mapped, missing transforms, lifecycle state copied as is, identical mappings, other sources.
`--from` reads a profile, a list of profiles or a configuration export, with transforms found in
the same files.

For every identity attribute the report also shows where else it is used, in the *Also used in*
column of each profile sheet and in two sheets: *Attribute usage* (one line per attribute: the
profiles that map it, the mappings and named transforms that read it, the source provisioning
policies that use it, and which sources) and *Usage detail* (one line per use). Provisioning
policies are read from every source of the tenant (a source that cannot be read is skipped with a
warning), or from a source export given to `--from`. Identity attributes used in rules (code)
cannot be detected.

**How the named transforms depend on each other.** The *Transform dependencies* sheet draws one
tree per identity attribute that uses a named transform: below it, what it depends on, down to the
last transform. Only named transforms and the identity attributes linking them appear, not what
happens inside each transform. A transform *calls* another one; an identity attribute *uses* a
transform; a transform *reads* an identity attribute, itself computed by other transforms. The
named transforms that nothing uses come last. Each tree folds with the + and - buttons of Excel,
and the PDF has the same trees.

```text
email                              identity attribute (Employees, inline transform)
└─ uses: Build email               lower: converts to lower case
   ├─ reads: firstname (Employees) identity attribute (Employees, named transform)
   │  └─ uses: Normalize name      normalizeNames: normalizes person names
   │     └─ calls: Clean name      trim: removes surrounding spaces
   │        └─ calls: Remove accents   decomposeDiacriticalMarks: removes accents
   └─ reads: lastname (Employees)  identity attribute (Employees, named transform)
      └─ ...
```

The *Transforms* sheet lists every named transform, used or not, with the transforms it calls,
those that call it, what it depends on and its definition.

**What each lifecycle state provisions.** The *Lifecycle states* sheet lists the lifecycle states of
each profile and what happens when an identity enters one: the accounts enabled, disabled or deleted
and on which sources (all sources, with exceptions, or a list), the access profiles granted, whether
all access is removed, who is notified, and how many identities are in it. *Lifecycle by source*
turns it around: one line per source, one column per state, with Enable, Disable or Delete. The
*Checks* sheet adds what is likely wrong: a value the `cloudLifecycleState` mapping can return that
is not a state of the profile or is disabled, a leaver state (inactive) that removes nothing, a
disabled state that still holds identities, and sources or access profiles that no longer exist.
With `--from`, the states a profile export lists (`lifecycleStates`) are used.

`mappings.html` shows the same as an interactive map, in any browser and without internet access:
every named transform and the identity attributes that link them, each one after what it depends
on. Click a transform (or find it with the search) to light up everything it depends on and
everything that depends on it, and *Only its chain* to see nothing else; the panel lists what it
calls, what calls it, the attributes it reads and uses it, and its definition. From there, *Show its
steps* and the *Attribute details* tab draw how one transform or one identity attribute computes
its value, step by step down to the account attributes. Zoom, move, and save any diagram as an SVG
image for a design document. `--format` chooses the files (`xlsx pdf html` by default).

### Identity attribute report

```bash
isc-reporter attribute department                         # one attribute
isc-reporter attribute department endDate email manager   # or several, by technical or display name
isc-reporter attribute cloudLifecycleState --query "identityProfile.name:Contractors"
```

A detailed report on the identity attributes given, in three parts:

- **Definition.** Its settings (type, multi-valued, searchable, standard or system) and, for each
  identity profile, how it is computed: source and account attribute, transforms, a plain
  explanation and the transform tree, with the points to check. Profiles that do not compute it are
  listed too.
- **Used by.** Everything that reads it: the mappings of other attributes, named transforms,
  provisioning policies (it is written to that target system), role and dimension membership
  criteria, segment visibility, account and manager correlation, and the workflows that name it.
  Rule code cannot be read.
- **Values.** Over the identities read (all, or those matching `--query`; `--max-identities` stops
  early): how many have a value, by identity profile, the distinct values and how often (the
  `--top` most frequent in the workbook, all of them in the CSV), and data quality checks:
  - empty although the profile maps it, or not mapped in the identity's profile;
  - extra spaces, and variants of the same value (case, accents, spaces);
  - placeholders (N/A, null, unknown...) and rare values that may be typos;
  - duplicates of an attribute that identifies people (uid, email, employee number, or any attribute
    almost always unique);
  - for dates: values that cannot be read, several formats, the date range;
  - invalid e-mail addresses, and values that are not a lifecycle state of the identity's profile.

Sheets: *Dashboard*, *Attributes*, *Mappings*, *Used by*, *Quality*, *Values*, *By profile*,
*Duplicates* and *Settings*. The values come from the search index, which holds every attribute
that has a value, searchable or not.

### Lifecycle states

```bash
isc-reporter lifecycle                                  # every identity profile
isc-reporter lifecycle --profile Employees --profile Contractors
isc-reporter lifecycle --from config-history/prod       # offline, from a snapshot or exported JSON
```

The documentation of the lifecycle states of each identity profile, rebuilt from its configuration:
what moves an identity from one state to another, what each state does, and what else depends on
the states. It reads only; `--format` chooses the files (`xlsx pdf docx html` by default).

- **The map.** One box per state, placed from left to right by the identity state it gives (none,
  active, inactive for a short time, for a long time), and one numbered arrow per transition, with
  its condition. The PDF, the Word document and `lifecycle.html` draw it; the workbook shows it as a
  matrix (*Lifecycle map*), states in lines (from) and columns (to), each cell holding the transition
  between them.
  Values the mapping gives that are not a state of the profile appear in their own boxes, in pink.
- **How the state is given.** The `cloudLifecycleState` mapping, read as ordered rules: the first
  whose conditions hold gives the state.

  ```text
  1. If 30 days have passed since HR System.endDate       -> terminated
  2. Otherwise, if HR System.endDate is reached           -> inactive
  3. Otherwise, if HR System.status is 'LEAVE' or 'SABBATICAL' -> gardenLeave
  4. Otherwise, if HR System.hireDate is reached          -> active
  5. Otherwise                                            -> prehire
  ```

  It reads `dateCompare` (with `now` and `dateMath` offsets), `conditional`, `lookup`, `firstValid`,
  `lower`, `upper` and `trim`, named transforms with their input, the Velocity `#if` / `#elseif` /
  `#else` of `static` transforms, and a value copied as is (it must equal the technical name of a
  state). Rules (code) cannot be read: the report says so.
- **The transitions.** Found by trying every combination of these conditions. *Time*: a date is
  reached (prehire to active on the hire date), which needs the nightly refresh. *Data*: a value
  read from the source changes (active to gardenLeave when the status becomes LEAVE). A state
  entered from every other state under the same condition, as when the state is copied from the
  source, is drawn once, from *Any other state*. A change of the dates themselves (an end date
  removed for a rehire), a state set by hand or with the API, and what rules decide are not drawn.
- **What each state does** when an identity enters it: accounts enabled, disabled or deleted, on
  which sources, access profiles granted, all access removed, who is notified, and *By source*: one
  line per source, one column per state.
- **Where the states are used.** Workflows triggered when the lifecycle state changes, with the
  states entered or left (also shown on the transitions they run on), workflow steps that set a
  state (`set-lifecycle-state`, by its id or name) or name one, role and dimension membership
  criteria (members get or lose the role), segments, identity attributes computed from the state,
  transforms, provisioning policies that write it to a target system, and connector rules whose code
  names it. A state is recognised when written as a whole value: between quotes, or after `:` or `=`.
- **Roles across the states.** A role whose criteria read the lifecycle state is listed with every
  state its criteria select, profile by profile, not only the states they name: *lifecycle state is
  not 'terminated'* selects all the others, *is 'active' or 'gardenLeave'* both, *starts with 'act'*
  every state that does. For each state, its members get the role *always*, *with its other
  conditions* (a department, for example), or the criteria *leave it out*; the criteria are also
  written in plain words (*department is 'Finance' and lifecycle state is 'active'*). Each state lists
  the roles its identities get.
- **Checks.** A value the mapping gives that is not a state of the profile, or a disabled state;
  identities left without a state; enabled states the mapping never gives; dates compared with today
  without `requiresPeriodicRefresh`; leaver states that remove nothing; inactive states that grant
  access; workflows or criteria on a state no profile has; a workflow on a transition the mapping
  never makes; sources and access profiles that no longer exist.

Sheets: *Dashboard*, *Lifecycle map*, *States*, *How it is given*, *Transitions*, *Used by*, *Roles*,
*By source*, *Mappings*, *Checks* and *Settings*. In `lifecycle.html`, click a state to light up its
transitions and see what it does, where it is used and its checks, or a number for the condition of
a transition; show only the transitions on a date or on a data change, and save the map as an SVG
image for a design document. It works in any browser, without internet access.

`lifecycle.docx` is the same documentation as a Word document to edit, complete and hand over, and it
says each fact once. Its first page has an *At a glance* box: the figures, and how many warnings each
chapter has. Then come a short introduction, a summary of the profiles, and a chapter per identity
profile: a summary, a box naming what needs a review, its map (a vector picture, sharp when zoomed or
printed) with the transitions, the rules that give the state, one table of its states (what each one
does to accounts and access, who is notified, the roles its identities get), one table of its roles
(the states that give them, their criteria in plain words), the other objects that use its states, and
the points to check with their details. The transform trees, the JSON of the mappings and the role
criteria as written are in the Excel file (*Mappings* and *Roles* sheets). Warnings, information,
enabled and disabled values are coloured; the header row of a table repeats on each page and no row is
split. The headings feed the table of contents, which Word fills in when it opens the document (it asks
to update the fields), and the navigation pane. The file is written without Word and without any extra
library.

### Transform analysis and optimized drafts

```bash
isc-reporter transforms
isc-reporter transforms --from exports/                # offline, from exported JSON
isc-reporter transforms --no-drafts --format xlsx      # the report only
```

Analyses every place a transform is defined: the named transforms, the identity profile mappings
and the fields of the provisioning policies, following
[SailPoint's guidance on transforms](https://developer.sailpoint.com/docs/extensibility/transforms/).
Each finding has a severity, the place (down to the step inside the transform), why it matters and
what to do:

- **Broken**: a reference to a transform that does not exist or names none, transforms calling each
  other in a loop.
- **Risky**: a lookup without `default` (SailPoint returns an error for any other value), an identity
  attribute read within an identity profile mapping (SailPoint advises against it: attributes are
  computed in parallel), a named transform that reads one source but is used by profiles of other
  sources, a comparison with `now` that is not refreshed nightly (to verify), a transform close to
  the 400 KB limit.
- **Bad data**: a `firstValid` that reads data with no fixed value to fall back on.
- **Performance**: `requiresPeriodicRefresh` set on a value that does not change on its own (no
  comparison with today's date, no other identity, no rule): the nightly identity refresh computes
  it again for every identity of the profile, for nothing.
- **Simplify**: duplicate named transforms, transforms that only call another one, transforms that
  apply the same logic to different inputs, inline copies of a named transform, blocks repeated in
  several places, nested `firstValid` or `concat`, choices that are never reached, double case
  changes, a `dateFormat` to the same format.
- **Maintenance**: transforms not used anywhere, complex transforms, rules, logic in Velocity
  templates.

The `optimized` folder holds the transforms, identity profiles and provisioning policies rewritten
with the *Simplify* changes, which give the same result: duplicates and aliases replaced by the
transform they repeat, repeated blocks moved to new `Shared ...` named transforms, nesting
flattened, needless steps removed. `changes.csv` lists every change with the logic before and
after, `delete.csv` the transforms no longer called once the drafts are applied. Nothing is sent to
the tenant: review the drafts, create the shared transforms first, then update the others, and check
a few identities with the identity profile preview. SailPoint's own transforms (`internal`) and
rules are never changed, and fixes that would change a result (adding a default, a fallback) are
only recommended. Forms and workflows are not read: check them before deleting a transform reported
as not used.

**Optimizing the whole tenant.** The *Optimization plan* sheet, first in the workbook and the PDF,
puts the suggestions in the order to apply them, each with its effect: fix the warnings, delete the
transforms not used, replace the duplicates and aliases, keep one transform per logic, share the
repeated blocks, apply the simplifications, remove the needless nightly refreshes, replace the rules
of the identity profiles. It ends with the number of custom named transforms now and after the plan
(*16 now, 11 after these steps* in the demo). Named transforms that differ only by the attribute they read
(`lower` of the AD `mail`, `lower` of the AD `login`...) are listed in *Same logic*: one transform
without `input` serves them all, each identity profile mapping giving its source attribute, or each
reference its `input`. *Cost by profile* counts the transform steps each identity profile runs for
one identity, the named transforms called included, now and with the drafts, and for all its
identities, with the attributes refreshed every night, the rules and the reads of other identities.
These counts are an estimate to compare profiles and measure the drafts, not a measured time; a
configuration snapshot holds no identity counts, so `--from` on a snapshot gives the steps per
identity only. *Complexity* shows where each named transform is used and for how many identities.

### Source migration analysis

![Source migration](https://raw.githubusercontent.com/NDIAYE-baoussou/isc-reporter/main/docs/images/migration.png)

```bash
isc-reporter migration --old-source "HR System"                       # the new source is not chosen yet
isc-reporter migration --old-source "HR System" --new-source "New HR"
# complete outputs/source-migration_<ts>/attribute-mapping.csv, then:
isc-reporter migration --old-source "HR System" --new-source "New HR" --attribute-map attribute-mapping.csv
isc-reporter migration --old-source "Active Directory" --from snapshot/  # offline, from a snapshot
```

Lists everything that depends on the source to replace, an HR system or any other, with what to do
for each object. The new source does not need to be known: without `--new-source` the actions say
*the new source*, the attributes in use are listed in `attribute-mapping.csv` to fill in, and no
draft is written.

- *Overview*: for each type of object, how many depend on the old source, how many with a warning,
  and what to do.
- *Impacts*: one line per part of an object that depends on the old source, with its impact and the
  action:
  - **roles and dimensions**: membership criteria on identity attributes computed from the old
    source (if `department` gets new codes, identities gain or lose roles, and their access, at the
    next identity refresh), criteria that read its accounts or entitlements, and the access profiles
    and entitlements of the old source they grant;
  - **access profiles** of the old source, with the roles, dimensions and lifecycle states that
    grant them and their segments;
  - **SoD policies** on its entitlements;
  - **lifecycle states**: those of the identity profile to recreate, and the account actions and
    access profiles that concern the old source;
  - **account and manager correlation**: of the old source, to recreate, and of the other sources
    when they use impacted identity attributes;
  - **provisioning policies** of the other sources: the fields that read the old source, and those
    that read impacted identity attributes (with attribute synchronization, new values are sent to
    the accounts: run `analyze-before-sync`);
  - **segments** whose visibility uses impacted identity attributes;
  - **workflows** and **connector rules** that name the old source, and the rules it runs;
  - **password policies** that cover it.
- *Roles* (also in `roles.csv`): one line per role or dimension to review, with what ties it to the
  old source (an identity attribute computed from it, its accounts or entitlements in the criteria,
  its access profiles), the criteria concerned, the impact and what to do, and its membership
  criteria in plain words (a role without criteria says so: requested, or a list of identities).
  *Criteria to update*: **yes** when they read the old source, **check** when they use identity
  attributes computed from it (to change only if the new source gives other values), **no** when the
  role is listed for its access profiles or entitlements.
- *Role criteria* (also in `role-criteria.csv`, the file to edit and import): one line per role or
  dimension with criteria, **all its criteria in one cell**, as text and in JSON, today and proposed:
  - *Role ID*, *Dimension ID* and *Criteria to update*;
  - *Criteria (text)*: `(identity.department EQUALS "Finance" AND identity.location EQUALS "Paris")
    OR HR.status EQUALS "A"` (`<source>.<attribute>` for an account attribute, `entitlement
    <source>.<attribute>` for an entitlement); a criterion with a list of values gives them between
    square brackets, `identity.jobCode EQUALS ["000200", "000017"]` (one of them);
  - *Criteria (JSON)*: the same criteria as `PATCH /roles/{id}` (path `/membership/criteria`) and
    `PATCH /roles/{id}/dimensions/{id}` take them, with `values` (a list) or `stringValue` (one value);
  - *New criteria (text)* and *New criteria (JSON)*: criteria met **through the old source or the new
    one**, so that members keep the role while both exist. Each criterion on an account attribute or
    entitlement of the old source gets its alternative on the new one, with the attribute of
    `attribute-mapping.csv`, within the three levels of criteria ISC accepts (`a AND old.x` becomes
    `a AND (old.x OR new.y)`). Those on identity attributes are copied, to add the values of the new
    source if they differ, and so are those of a role listed only for its access (they do not depend
    on the old source);
  - *New criteria note*: what is left, an attribute without counterpart, entitlement values to
    replace, or `<new source id>` while the new source does not exist.

  The criteria columns are in a monospaced font, on one line: the formula bar shows the whole of
  them. Criteria longer than a cell holds (32,000 characters, for a role with hundreds of values) are
  in `role-criteria/<Role ID>.txt` and `.json` (`.new.txt` and `.new.json` for the new ones), the cell
  giving that file: nothing is cut. In both CSV files each role is on one line, so Excel and any
  import tool read them as they are.

Once the new source is given, each old account attribute is matched to it (mapping file, or same
name in its account schema), every mapping is shown before and after, and draft JSON is written for
the new identity profiles and transforms. Transforms are copied with a suffix so both sources can
run in parallel (`--in-place` to update them instead).

With `--from`, objects are read from the export; a snapshot holds them all, and a type that is
missing is shown as *not analysed*. A snapshot does not hold entitlements, so SoD policies and roles
are checked against the entitlements of the access profiles of the old source only. Rules are found
by the source name or id in their code, a workflow by the same in its definition. The code of cloud
rules cannot be read through the API. Applications, certification campaigns, access request settings,
service desk integrations and saved searches are listed as next steps, not analysed.

### Before enabling attribute synchronization

```bash
isc-reporter analyze-before-sync "Active Directory"
isc-reporter analyze-before-sync "Active Directory" --map location=physicalDeliveryOfficeName
isc-reporter analyze-before-sync "Active Directory" --map-file extra-mapping.csv --only-map
isc-reporter analyze-before-sync "Active Directory" --format xlsx pdf csv --threshold 5
isc-reporter analyze-before-sync "Active Directory" --exclude title,department --exclude "extensionAttribute*"
isc-reporter analyze-before-sync "Active Directory" --exclude-file never-synced.txt
```

(`analyzebeforesync` also works.) Enabling attribute synchronization on a source can send a bulk of
updates to the target system. The command changes nothing: it reads the source's provisioning
policy, finds the fields mapped directly to an identity attribute (ISC only synchronises those),
reads the accounts of the source and the identities they belong to, and counts what ISC could
write: values **added**, **changed**, **cleared** (the riskiest) or changed in **case only**.

`--map IDENTITY=ACCOUNT` (repeatable) and `--map-file` (a CSV with `identity_attribute;account_attribute`)
add comparisons that are not in the policy yet; `--only-map` uses only those; `--usage` reads other
policy usage types than `CREATE`. A verdict (*No update expected*, *Limited updates*, *Bulk update
expected*) is given, a bulk update being flagged when a value would be cleared or when `--threshold`
percent of the accounts (default 10) would be updated.

Attributes that will never be synchronised (switched off in the source's attribute sync settings, or
owned by the target system) can be left out with `--exclude` (repeatable, comma-separated) or
`--exclude-file` (one per line, `#` for comments, handy for a list kept with your project). Give an
account or identity attribute name, with `*` and `?` as wildcards, or an `IDENTITY=ACCOUNT` pair to
leave out one mapping only; case is ignored. Excluded attributes are neither compared nor counted in
the verdict; they are listed in the *Excluded* sheet and in the checks, and a name that matches
nothing is reported, in case of a typo.

Sheets: *Dashboard*, *Attributes* (per mapped attribute: accounts compared, added, changed, cleared,
share, risk), *Accounts* (worst first), *Changes* (current and new value of every update; the CSV has
them all), *Not analysed* (policy fields that are not a direct copy), *Excluded* (with `--exclude`),
*Checks*. Every difference is
counted, as if ISC evaluated all accounts, so read the figures as an upper bound. The *Changes*
sheet contains real attribute values: protect the file.

### Leavers who still have access

```bash
isc-reporter leavers                                       # states configured as inactive
isc-reporter leavers --states inactive gardenLeave inactive30j out
isc-reporter leavers --date-attribute endDate --grace 1 --exclude-source "Payslip Portal"
```

Lists the identities in a leaver lifecycle state that still have enabled accounts. By default the
leaver states are the lifecycle states configured as inactive in the identity profiles; give your
own with `--states`. Disabled accounts and accounts of authoritative sources are left out
(`--include-authoritative` keeps the latter), as are the sources given with `--exclude-source`.

For each enabled account, the lifecycle state's configuration gives the cause: *Should be disabled*
(or *deleted*) means the state should have done it, so provisioning failed, is pending or was
undone; *Not covered by the lifecycle state* means nothing disables accounts of that source, a
configuration gap. With `--date-attribute` (the identity attribute holding the departure date,
ISO 8601, dd/MM/yyyy or yyyyMMdd) the report shows the days since leaving, and with `--grace` the
accounts still enabled after that many days. Sheets: *Dashboard*, *Leavers with access*, *Enabled
accounts* (privileged first), *By source*, *Lifecycle states* (their account actions) and
*Settings*.

### Externals who left

```bash
isc-reporter externals --source "Contractors" --days 90                    # a non-employee source
isc-reporter externals --source "Interns file" --days 30 --account-attribute contractEnd
iscr-clean externals outputs/externals_<ts>.plan.json --env prod           # checks again, deletes nothing
iscr-clean externals outputs/externals_<ts>.plan.json --env prod --apply   # deletes, once confirmed
```

**1. Analyse (`externals`, read-only).** Lists the accounts of non-employee and delimited file
sources whose end date is at least `--days` days past. The end date is the one of the non-employee
record, or the account attribute `endDate`; `--account-attribute` gives another (run once per
source when they differ). Dates can be ISO 8601, yyyyMMdd, dd/MM/yyyy or MM/dd/yyyy: the values of
the attribute tell which of the last two it is, and a date that reads both ways (03/04/2026) is
never guessed; `--date-format` gives the format.

Deleting the account of the source an identity profile is built from deletes the identity too
(SailPoint documents it for non-employee sources). An account that ended is **to delete** when:

- the identity's end date (`--identity-attribute`, `endDate` by default; `''` not to compare) is
  also at least `--days` days past;
- its identity profile is built from this source;
- the deletion can be done: a readable date and, for a non-employee source, the non-employee
  record of the account (matched on its account name; the *Settings* sheet says how many records
  were read).

Otherwise it is **to review**, with the reasons. What the deletion leaves behind does not stop it,
and is listed as **warnings**: the identity's enabled accounts on other sources, which become
uncorrelated *with their access* (the *Left uncorrelated* sheet lists them, to disable or delete),
the objects it owns (sources, roles, access profiles, entitlements, applications, governance
groups), the identities it manages, and a lifecycle state that is not a leaver state (one
configured as inactive, or one of `--states`). With `--strict`, these are reasons to review
instead.

Sources of SailPoint Non-Employee Risk Management (NERM), a separate product, are analysed the same
way, with their account attribute `endDate` (or `--account-attribute`). Their accounts to delete
are deleted in NERM, by deleting or ending the profile there: they are not in the plan.

Accounts that ended more recently are **left recently**, with the first day they can go. Sheets:
*Dashboard*, *To delete*, *Left uncorrelated*, *To review*, *Left recently*, *By source* and
*Settings*. The accounts to delete are also written to a plan, `<output>.plan.json`, with their
warnings: remove from it the accounts to keep.

**2. Delete (`iscr-clean externals`, a separate command).** It reads the plan, connects to the
environment named with `--env` and checks that it is the tenant of the plan. Then it runs the
analysis again with the plan's settings, and skips every account that changed: gone, end date
moved, now to review, another identity or record. Without `--apply` it stops there and writes
`checked.csv`. With `--apply`, after you type `delete <count>` (or give `--confirm <count>`), it:

1. saves a backup: the accounts, records and identities as JSON, and the export of each
   non-employee source;
2. deletes the non-employee record (ISC deletes the account and the identity), or the account of a
   delimited file source;
3. writes each result to `deleted.csv` as it goes, and stops on a permission error or after 5
   failures in a row.

It refuses a plan older than `--max-age` days (7) and more than `--max` accounts in one run (100).

> **Delimited file sources.** ISC only deletes the account it holds: remove the rows from the file
> too, or the next aggregation brings the accounts and their identities back. Try one account in
> a sandbox first, to see how your tenant removes its identity.

### Before enabling a role

```bash
isc-reporter role-impact "Finance Analyst"
isc-reporter role-impact "Finance Analyst" --query 'attributes.cloudLifecycleState:active'
isc-reporter role-impact --from finance-analyst-draft.json      # a draft with new criteria
```

Enabling a role assigns it to every identity its membership criteria select, and ISC provisions
its entitlements to them, creating accounts where needed. The command changes nothing: it reads
the role, the entitlements of its access profiles and its own, every identity (or those matching
`--query`) with its access and accounts, and the accounts of the sources that account criteria
read, then evaluates the criteria for each identity. With `--from`, the role comes from a JSON
file (as the roles API returns it, or a configuration export with the role name given) so that new
criteria can be tested before they are saved.

Each identity concerned gets an outcome: *Gets the role and new access* (the entitlements to
provision, with *new account* when it has none on the source), *Gets the role, access already
held*, *Already has the role*, *Loses the role* (assigned by the criteria, no longer matches them),
*Has the role outside the criteria* (requested), and *Has the access without the role* (holds all
of it without matching: the criteria may be too narrow). Sheets: *Dashboard*, *Identities*,
*Provisioning* (one line per entitlement to provision, privileged first), *Entitlements* (who
holds each one), *By source*, *Role* (its criteria in plain text).

The criteria are evaluated by the command, as ISC is expected to: values compared ignoring case, a
multi-valued attribute matching when one of its values does. On a role already assigned by its
criteria, few *Loses the role* and *Gets the role* lines confirm that the evaluation matches the
tenant. The criteria of dimensions are not analysed.

### Attribute values for an HR migration

```bash
isc-reporter values departmentDescription jobCode+jobName                 # alias of attribute-values
isc-reporter values department --query 'attributes.employeeType:"Intern"'
isc-reporter values department jobCode jobCode+jobName --format xlsx pdf csv
```

Before the HR data changes, this lists every value the identities have today, so that the HR team can map
each one to its new value, and new rules and roles can be defined on them. Give any identity attribute, by
its technical or display name; join attributes with `+` to list their combinations, such as a job code with
its job name. `--query` keeps only the identities a search query selects, for example the interns. The
command changes nothing.

The workbook has a *Summary* sheet (per attribute: the identities with a value and without, the distinct
values, the most common one, the values to check) and one sheet per attribute or combination: one line per
value, most identities first, with the share of the identities read, the identity profiles, three examples
and *To check*. *To check* flags:
- a value written in several ways (`'Finance'` and `'finance '`);
- spaces at an end;
- in a combination, a value that comes with several values of the other attributes (job code `200` with
  two job names, or one job name with two codes).

`(no value)` counts the identities without one. An identity with several values (a multi-valued attribute)
counts once for each.

CSV templates, to give the new values:
- `value-mapping.csv` has one line per value of each single attribute, with a *New value* column (several
  values separated by `|`, `(none)` when the value no longer exists). It is the file
  `role-analysis --value-map` reads, so the new values given once rewrite the role criteria.
- Each combination has its own file (`jobCode+jobName.csv`), with a *New* column per attribute.

### Role analysis for an HR migration

```bash
isc-reporter role-analysis --old-source "HR System"            # alias: roles
# the HR team fills the 'New value' column of outputs/role-analysis_<ts>/value-mapping.csv, then:
isc-reporter role-analysis --old-source "HR System" --value-map value-mapping.csv
isc-reporter role-analysis --no-identities                     # the configuration only, faster
isc-reporter role-analysis --from snapshot-acme/                # a snapshot: no identities either
```

When an HR source is replaced, identity attributes such as the department, the job code or the
lifecycle state may get other values (new codes, another case or format). The roles select their
members on these values: an identity whose value changes loses the roles that used the old one,
and their access, at the next identity refresh. The command reads every role and dimension, the
identities (or those matching `--query`) and the accounts the criteria read, and changes nothing.

For the HR team, *Values* lists each value of a criterion, with the roles that use it and how many
identities have it today: *department is 'Finance': 12 roles, 85 identities*. A value no identity
has never matches: an old value, or a value whose format changed, with the close values the
identities have (*'000200'*: *'200' (43)*). `value-mapping.csv` lists every value of an identity
attribute in the criteria. With `--old-source`, the attributes computed from that source are
flagged (*Changes with the migration*) and the values of the others are already filled in as they
are, so only those that may change are left to the HR team. In *New value*, write the new value,
several separated by `|`, or `(none)` when the value no longer exists.

For the migration team, *Attributes* gives each attribute the criteria read, where it comes from
(*HR System: dept*), how many roles use it and how many identities have a value; *Roles* gives each
role and dimension with its criteria in plain words, the access profiles and entitlements it grants
(one per line), the identities they select today and the values no identity has. Run again with `--value-map`: *New criteria* gives the criteria with the
new values (*to update*, *to complete* when values are still to define, *to rewrite by hand* when
every value of a criterion is removed), and `new-criteria/<role id>.json` the JSON Patch body of
each one to update (`PATCH /roles/{id}`, path `/membership/criteria`). A criterion whose values are
all removed is left out when that keeps its meaning (*is not 'Interns'* under AND).

*Optimization* lists the ways to have fewer roles, with the roles fewer for each: delete the roles
that grant nothing, are disabled or select nobody (unless the identities have their values in
another format: those are to correct, and not counted); merge those with the same criteria, the same
access (one role with the criteria of both, `department is 'IT' or 'Operations'` when only the
values differ), the same criteria once the new values are applied (two departments merged by the
new HR source), or the same identities; delete a role whose members all get its access from
another one. *Basis* says whether a suggestion holds by the configuration, or only for today's
identities (to check it is not by chance). Information only: roles built the same way for each
value (*one role per department*), roles selecting one identity, and parts of the criteria every
identity meets. The dashboard counts the roles today and after the suggestions. Before merging,
check the owners, who can request the roles, their segments and certifications.

The *Dashboard* sheet, and the first pages of the PDF, are made to present to the HR team **how the
change of the attribute values impacts the roles**. With `--old-source`, it covers the attributes
computed from that source; without it, every attribute the roles use.
- **Four figures:** the attributes the roles use, the roles that depend on them, the people in these
  roles, and the values the HR team still has to give.
- **Two charts:** the people in the roles that depend on each attribute, and the values with the most
  people.
- **How the change impacts us, attribute by attribute:** where the value comes from in the HR source,
  the values the roles use, the roles that depend on it, the people in these roles and the values to
  give. Under it, why it matters: roles select people on these values at each identity refresh, so a
  value that changes without the roles being updated takes these roles and their access away.
- **The values to give**, with the most people first, and the roles that use each one.
- **Next steps:** who does what (HR team, Migration team, Role owners), in a few lines.

The PDF then lists every value the roles use. The details for the migration team stay in the
sheets: Attributes, Values, Roles, Optimization, New criteria.

Identities are selected as in `role-impact` (values compared ignoring case, a list of values: one
of them), with the identities of each value as sets: thousands of roles over tens of thousands of
identities take seconds. Criteria on accounts or entitlements are evaluated with the accounts and
the access read; roles with dimensions are not merged.

### Configuration snapshot

```bash
isc-reporter snapshot -o config-history/prod                         # every type
isc-reporter snapshot -o config-history/prod --only transforms identity-profiles
isc-reporter mappings --from config-history/prod                     # a report from it, offline
```

Saves the configuration of the tenant as JSON, one file per object and one folder per type:
`transforms`, `identity-profiles` (with their lifecycle states), `identity-attributes`, `sources`
(with their schemas, provisioning policies and account correlation), `roles` (with the dimensions of
dynamic roles), `access-profiles`, `segments`, `connector-rules`, `workflows`, `sod-policies`,
`governance-groups` and `password-policies`. `snapshot.json` says from which tenant and endpoint each
type was read, when, and what changed since the previous snapshot.

Taken again into the same folder, a snapshot rewrites only the files of the objects that changed,
adds the new ones and removes those deleted in the tenant. Keep the folder under git and its history
is the history of the configuration: `git diff` shows what changed between two snapshots, `git log
-- transforms/` when each transform changed.

```bash
git init config-history/prod                                         # once
isc-reporter snapshot --env prod -o config-history/prod
git -C config-history/prod add -A && git -C config-history/prod commit -m "Snapshot"
```

So that the files only change when the configuration does, keys and lists of references are kept in
a fixed order, and the fields that change on their own are left out: modification dates, identity,
member and execution counts, the refresh flag of identity profiles, source health and aggregation
state. Reports run from a snapshot therefore show no identity counts.

Secrets are replaced by `(redacted)`: passwords, tokens, client secrets and API keys of the sources
and workflows, the connector attributes listed as encrypted, and the static values of password
fields in provisioning policies. Look through the files once before sharing the folder: a secret
kept under an unusual name, in a description for example, cannot be recognised. A snapshot is for
history and comparison, not for restoring: nothing is sent back to the tenant.

The folder must be new, empty (a new git repository is fine) or hold an earlier snapshot of the same
tenant, so that another folder or the snapshot of another tenant is never overwritten. A type that
cannot be read (a scope missing from the token) is reported, and its files from the earlier snapshot
are kept. Cloud rules (their code is not available from the API), forms and notification templates
are not included.

## Roadmap and contributing

[ROADMAP.md](https://github.com/NDIAYE-baoussou/isc-reporter/blob/main/ROADMAP.md) describes where
the project is going; the next milestone is one format for every finding, with JSON output for
automation. Contributions are welcome: a new check or report, test fixtures, documentation, or
simply trying a command on your tenant and telling what you found. See
[CONTRIBUTING.md](https://github.com/NDIAYE-baoussou/isc-reporter/blob/main/CONTRIBUTING.md) and
the [Code of Conduct](https://github.com/NDIAYE-baoussou/isc-reporter/blob/main/CODE_OF_CONDUCT.md).
Report security problems privately, as described in
[SECURITY.md](https://github.com/NDIAYE-baoussou/isc-reporter/blob/main/SECURITY.md). Changes are
listed in [CHANGELOG.md](https://github.com/NDIAYE-baoussou/isc-reporter/blob/main/CHANGELOG.md).

## Development

```bash
python -m venv .venv && . .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
ruff check src tests
```

Tests need no tenant: the SDK is replaced by recording fakes and the real SDK models are used to
check what would be read.

Continuous integration runs the tests on Windows, Linux and macOS with Python 3.10 to 3.15, on
every change and every Monday with the latest release of every dependency, checks those
dependencies for known vulnerabilities with `pip-audit`, and installs the built package.
Dependabot proposes the updates of the GitHub Actions and of the dependency ranges.

## License

[MIT](https://github.com/NDIAYE-baoussou/isc-reporter/blob/main/LICENSE)
