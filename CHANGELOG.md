# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/)
and the project uses [semantic versioning](https://semver.org/).

## [Unreleased]

## [0.14.0] - 2026-12-07

- New command **`attribute-values`** (alias `values`): the values the identities have today for any
  identity attribute, or combination of attributes (`jobCode+jobName`), over every identity or those a
  search query selects (`--query 'attributes.employeeType:"Intern"'`). For each value: how many identities
  have it, their share, the identity profiles, examples, and what to check (one value written in several
  ways, spaces at an end, a code with several names). CSV templates have a *New value* column for the HR
  team; `value-mapping.csv` is the file `role-analysis --value-map` reads.
- `role-analysis --value-map`: an empty line no longer erases the new value given to the same value written
  another way (`'finance '` and `'Finance'`).

## [0.13.2] - 2026-12-04

- `role-analysis`: the *Dashboard* sheet, and the first pages of the PDF, are simpler and made to present
  to the HR team **how the change of the attribute values impacts the roles**: four figures (the
  attributes the roles use, the roles that depend on them, the people in these roles, the values to
  give), two charts, the impact attribute by attribute (where the value comes from, its values in the
  roles, the roles and the people concerned), the values to give with the most people first, and the
  next steps. The PDF then lists the values the roles use; the details stay in the sheets. With
  `--old-source`, the title is *How the <source> migration impacts our roles*.

## [0.13.1] - 2026-12-04

- `role-analysis`: the *Roles* sheet and `roles.csv` give the names of the access profiles and the
  entitlements each role or dimension grants (one per line; joined by ` | ` in the CSV), instead of
  their number.

## [0.13.0] - 2026-12-04

- New command **`role-analysis`** (alias `roles`), for the migration of an HR source and to have fewer
  roles. It lists every identity attribute and value the criteria of the roles and dimensions use,
  with the roles that use each value and how many identities have it today; the values no identity
  has, with the close values the identities have (an old format: `'000200'` and `'200'`); where each
  attribute comes from and, with `--old-source`, those whose values may change with the migration.
  `value-mapping.csv` is for the HR team to give the new values; given back with `--value-map`, the
  criteria are rewritten with them, with a JSON Patch per role to apply. The *Optimization* sheet
  lists the roles to delete (granting nothing, disabled, selecting nobody, covered by another role)
  or to merge (same criteria, same access, same criteria with the new values, same identities), with
  the proposed criteria and how many roles fewer; the dashboard gives the count today and after.
  The *Dashboard* sheet also has tables under its charts: what to do (who does what, and where), the
  values the HR team has to give, the roles most affected by the migration, a summary of the
  suggestions and one line per attribute. The PDF has the same tables after its charts, except the
  one per attribute.
- The interactive HTML pages (`doc`, `source-doc`, `mappings`, `lifecycle`, `workflow-doc`) showed an
  empty page in the previews of Teams, SharePoint and OneDrive, which do not run the script of an HTML
  file. They now say so at the top, with what to do (download the file and open it in a browser), and
  `doc` shows the summary of each area and every point to check without its script. The search box only
  shows when it works.

## [0.12.1] - 2026-12-03

- Role criteria with **a list of values** (`"values": ["000200", "000017"]`, `stringValue` null, as ISC
  gives several values of one criterion) lost their values: the SDK models drop that field. Roles and
  dimensions are now read as the API sends them, so `migration`, `attribute`, `lifecycle`,
  `source-doc` and `role-impact` keep every value. The JSON of *Role criteria* gives them back in `values`, the text
  between square brackets (`identity.jobCode EQUALS ["000200", "000017"]`), the plain words as a list
  (`job code is '000200' or '000017'`), and `role-impact` matches one of them (none of them for
  `NOT_EQUALS` and `DOES_NOT_CONTAIN`).

## [0.12.0] - 2026-12-02

- `onboarding` (`kpi`) speaks to management in **applications and environments** instead of sources:
  the environment is read at the end of the source name (`Cegid - QAL` is the QAL environment of
  Cegid; `Cegid User`, with no environment and starting with Cegid, its production). An application is
  *onboarded* when its production is connected and *in progress* while only its test environments are.
  The dashboard counts the applications onboarded, in production and in progress, the environments
  connected (production and test), those managed automatically, those users can request, those with a
  connection error; the sheets and CSV files are *Applications onboarded*, *Applications in progress*
  and *Environments connected*. `--mapping` places the sources named otherwise (a CSV file with *Name in
  ISC*, *Application* and *Environment*, as in the environments CSV).
- The doughnut legends of the PDF reports stay in one column (a second one ran past the chart).
- `migration`: the *Role criteria* sheet and `role-criteria.csv` give **all the criteria of a role in one
  cell**, one line per role or dimension, as text (`identity.department EQUALS "Finance" AND ...`) and
  in JSON, today (*Criteria (text)*, *Criteria (JSON)*) and proposed (*New criteria (text)*, *New
  criteria (JSON)*, *New criteria note*), with the role and dimension ids: the file to edit and import.
  They replace the line per single criterion. The *Roles* sheet and `roles.csv` keep the analysis and
  the criteria in plain words. Criteria longer than a cell go to `role-criteria/<Role ID>.txt` and
  `.json`.

## [0.11.0] - 2026-12-02

- `onboarding` (alias `kpi`): **KPIs for management** on the sources and applications created over a
  period (by default the last 12 months; `--months`, `--since`, `--until`), per month (`--by week`,
  `quarter` or `year`), compared with the same period before: how many were created and how many there
  are, how many new sources ISC provisions automatically, those in error, the new applications in the
  Request Center, and what the new sources can do (account creation, enable / disable, passwords,
  unlock...) from their features, in a dashboard workbook, a PDF and CSV files.
- The bar charts of the reports count one by one when their values are small (no 0.5 on the axis).
- `migration`: the role criteria open whole and in place in Excel. `roles.csv` has one line per role
  (the lines of a cell joined by ` | `), which Excel and import tools read as is; criteria longer than a
  cell (32,000 characters) go to `role-criteria/<Role ID>.json` (`.new.json` for the new ones) instead
  of being cut, the cell giving the file; the JSON of the *Roles* sheet is on one line (no more rows too
  tall to show it); `role-criteria.csv` lists each single criterion. The criteria in plain words give
  every value, and the new criteria of a role that does not depend on the old source are a copy of its
  criteria, to change them all the same.

## [0.10.2] - 2026-12-02

- `migration`: the *Roles* sheet and `roles.csv` **prepare the update of the role criteria**: whether
  they have to change (*Criteria to update*: yes, check or no), the role and dimension ids, the criteria
  in JSON as the API takes them back, and *New criteria (JSON)* to review and complete: met through the
  old source or the new one, with the attributes of `attribute-mapping.csv`, within the three levels of
  criteria ISC accepts, and a note on what is left to do. A role without criteria now says so (requested,
  or a list of identities) instead of an empty cell.
- `migration`: a **Role criteria** sheet with one line per single criterion of these roles (current and
  new) to filter by source, attribute or value; the JSON of the *Roles* sheet is in a monospaced font.

## [0.10.1] - 2026-12-01

- `migration`: a **Roles** sheet, a section of the PDF and `roles.csv`, with one line per role or
  dimension to review: what ties it to the old source, the criteria concerned, the impact, what to do,
  and the whole of its membership criteria in plain words and as written. They were only lines of the
  *Impacts* sheet, among the other objects, although the dashboard counted them.

## [0.10.0] - 2026-12-01

- `applications` (alias `apps`): **the applications with the fields you choose**, in a workbook, a PDF
  and CSV files. `--columns` takes any field of an application (owner, account source, Request Center
  and access request settings...), of its access profiles (`accessProfileCount`, `accessProfiles.name`)
  or any other field the tenant returns, with readable headers; `--list-fields` lists them all.
  `--expand access-profiles` gives one line per access profile; `--name`, `--filter` and `--group-by`
  narrow and summarise. The access profiles, one call per application, are read only when needed.
- `doc` (alias `config-doc`): **all the configuration in one interactive page**, for the engineers:
  sources, identity attribute mappings and transforms, lifecycle states and roles, workflows, each in a
  tab, with all their report shows. An overview counts what each area holds and lists every point to
  check of the tenant, narrowed by area or severity, each opening what it is about. One search covers
  every source, identity attribute, named transform, identity profile, lifecycle state, role and
  workflow (`/` to search). Links lead from one area to another (a workflow that names a source opens
  it, a workflow on a lifecycle state opens the workflow), only to what the page documents, with Back.
  One HTML file that works offline; `--from` reads a snapshot, `--only` chooses the areas, and an area
  that cannot be read is left out with the reason. The demo includes it (`configuration.html`).
- The Word and PDF documentation of `lifecycle` and `source-doc` says each fact once, about half as long:
  - `lifecycle`: one table of the states per identity profile (what each does, the roles its identities
    get) instead of a section per state that repeated the transitions and the rules; one table of roles
    per profile, and no chapter of all the roles; the other objects that use the states apart from the
    roles. The transform trees, the JSON of the mappings and the criteria as written are in the Excel
    file only. The *States* sheet has a *Roles* column.
  - `source-doc`: a short identity card (role, connector, how ISC changes its accounts, owner, health,
    accounts), no table of the data flow under its map, what depends on a source as one line per type,
    only the lifecycle states that act on its accounts. The account schema, the correlation as
    configured and the identifiers are in the Excel file, whose *Sources* sheet now has the *Id*.
  - The box at the start of a chapter names its warnings and where they are; their details are only in
    its points to check. The first page counts the warnings of each chapter.

## [0.9.1] - 2026-12-01

- `lifecycle` stopped while writing its PDF (`LayoutError: ... too large on page`) when a role's
  criteria were long, such as hundreds of conditions: a row of a PDF table cannot run over two pages.
  A cell of any PDF table that would not fit is now cut at half a page, at the end of a word, with a
  note that the Excel file has the whole text. In Word, a row taller than a page may now break across
  pages, instead of Word hiding what does not fit.
- Role criteria in plain words say the values of one attribute once: *lifecycle state is 'active' or
  'gardenLeave'*, *is neither 'inactive' nor 'terminated'*, and a long list in short: *department is
  one of 400 values ('A', 'B'... and 392 more)*.

## [0.9.0] - 2026-12-01

- `workflow-doc` (alias `workflows`): the documentation of the workflows, rebuilt from their
  configuration, in a workbook, a PDF, a Word document and an interactive page that works offline.
  - **A map of all the workflows**: what starts them (each event, a schedule, a call to their
    API), the workflows, and what they act on (the accounts of each source, access, emails, each
    other system they call, forms).
  - **The flow of each workflow** from top to bottom: its trigger, its steps in order, the numbered
    branches of its conditions with their condition in words, its loops; the steps nothing leads to
    and the steps that do not exist stand out.
  - For each workflow: what starts it (the event, its filter in words, its schedule), each step in
    plain words with its inputs (`$.getIdentity.attributes.department` reads *attributes.department
    of step 'Get Identity'*), the data it reads, what it changes or sends, the objects it names
    (sources, identity attributes, lifecycle states, roles, access profiles, forms, governance
    groups) and whether they exist, its recent runs. On a tenant, actions and triggers are named as
    in its workflow library.
  - Checks: missing or unreachable steps, a condition without a default branch, a trigger on every
    change of every identity without a filter, a call in clear text or without authentication, a
    secret in a URL, a missing object, frequent or recent failures.
  - Secrets (passwords, tokens, client secrets, authorization and key headers, keys in URLs) are
    hidden before anything is written. `--workflow` chooses the workflows; `--from` reads a
    snapshot. The demo includes the report.
- The interactive pages (`mappings`, `lifecycle`, `source-doc`, `workflow-doc`) are easier to scan:
  - a summary bar at the top: warnings, information and the key counts of what is shown (states,
    transitions, steps, runs, failures, objects not found...), each a click away from what it counts;
    in `mappings`, it filters the list to the transforms not found, not used or in a circular
    dependency, or to the identity attributes with warnings;
  - the checks can be narrowed to the warnings or the information, and a check about a step or a
    state opens it;
  - severities, statuses (enabled, disabled, not found, failed) and warning counts are coloured
    pills; the tab of the checks shows the number of warnings in red;
  - tables: numbers aligned to the right, identifiers in monospace, words no longer cut in the
    middle, light stripes, and cells taller than six lines folded behind *Show all*;
  - the details panel is in sections (overview, logic, relationships, points to check), and JSON
    definitions and transform trees are bounded blocks with a *Copy* button;
  - the toolbar keeps the view and filter buttons apart from the export ones, and the active
    filter or tab is filled with the accent colour.
  The pages share these styles and this script (`templates/report.css` and `report.js`).
- `lifecycle`: **a role is listed in every lifecycle state its criteria select**, not only the states
  they name: *lifecycle state is not 'terminated'* selects all the others, *is 'active' or 'gardenLeave'*
  both, *starts with 'act'* every state that does, and conditions on other attributes are taken into
  account. For each state, the members of a role get it *always*, *with its other conditions*, or the
  criteria *leave it out*. A new *Roles* sheet, PDF section, Word chapter and HTML tab give one line per
  role with its states profile by profile and its criteria in plain words (*department is 'Finance' and
  lifecycle state is 'active'*); each state lists the roles its identities get. Before, *is not
  'terminated'* was only shown as 'terminated: does not match'.
- The Word documents (`lifecycle`, `source-doc`, `workflow-doc`) are written for readers who do not
  configure ISC:
  - an *At a glance* box on the first page: the figures and the warnings to review;
  - each chapter opens with a plain summary (*This workflow runs when this happens: Identity Attributes
    Changed, only when lifecycle state changes to 'terminated'. It changes accounts on Active Directory
    and calls servicenow.example.com.*) and a box of what needs a review, or that nothing does;
  - technical details (transform trees, JSON definitions, the filter of a trigger, the inputs of the
    steps, account schemas, identifiers) come last in each chapter, in bordered monospaced boxes;
  - warnings, information, enabled, disabled, missing and failed values are coloured, a table's caption
    stays with it, its header row repeats on each page and no row is split;
  - correlation is written in words (*an account belongs to the identity whose uid is the same as its
    employeeID*), steps as what they do.
- `workflow-doc`: trigger filters in words everywhere (*only when lifecycle state changes to
  'terminated'*, *only when the source name is 'HR System' and the status is 'Error'*).
- PDF tables: a very long word in one column no longer leaves another narrower than its margins,
  which stopped the PDF.

## [0.8.2] - 2026-11-30

- `lifecycle` no longer seems blocked on a `cloudLifecycleState` mapping with a long `#if` /
  `#elseif` chain whose conditions combine several tests: what follows each condition was repeated
  for each way it can be false, so the rules grew exponentially (12 branches of 3 tests: 797,161
  rules). They now grow with the length of the chain, with the same result. A mapping that still
  gives more than 1,000 rules is reported as too complex instead of being read. The log now shows
  each step after the tenant is read: the search for uses of the states, each profile with how long
  its mapping took, and each file written.

## [0.8.1] - 2026-11-30

- Publishes the changes of 0.8.0, which PyPI refused: the package summary was longer than its
  limit of 512 characters. A test now checks it.

## [0.8.0] - 2026-11-30

- `lifecycle`: the documentation of the lifecycle states of each identity profile, rebuilt from its
  configuration, in a workbook, a PDF, a Word document and an interactive page that works
  offline.
  - **A map of the states** with a numbered arrow for each transition and its condition
    (*HR.endDate is reached*, *30 days have passed since HR.endDate*, *HR.status becomes 'LEAVE'*),
    drawn in the PDF and the page, and as a from/to matrix in the workbook. Transitions on a date
    and on a change of source data are told apart.
  - **How the state is given**: the `cloudLifecycleState` mapping as ordered rules. It reads
    `dateCompare` with `now` and `dateMath` offsets, `conditional`, `lookup`, `firstValid`, case
    changes, named transforms with their input, Velocity `#if` / `#elseif` / `#else`, and values
    copied as is.
  - **What each state does**, and **what uses the states**: workflows triggered when the state
    changes (with the states entered or left) or that set one, role and dimension criteria,
    segments, identity attributes, transforms, provisioning policies and connector rules.
  - **Checks**: values that are not states, disabled states the mapping gives, identities left
    without a state, states the mapping never gives, dates compared with today without
    `requiresPeriodicRefresh`, workflows or criteria on a state that does not exist, a workflow on a
    transition the mapping never makes.
  - **A Word document** (`--format docx`, one of the defaults) to edit and hand over: a chapter per
    identity profile with its map as a vector picture (EMF), the transitions, the rules, each state
    in detail, what uses the states and the points to check, with a table of contents. It is
    written without Word or any extra library. The PDF map now has its legend too.
  - `--from` reads exported JSON or a snapshot, offline. The demo includes the report.
- `source-doc`: the documentation of the sources, rebuilt from the configuration, in a workbook, a
  PDF, a Word document and an interactive page that works offline.
  - **A map of the source landscape**: the sources that create identities or feed their
    attributes, the identity profiles, the sources ISC writes to, with a numbered arrow for each
    flow; and **the data flow of each source**: where what ISC writes to it comes from, where what
    it feeds goes.
  - For each source: its identity card, its account schema with what reads and writes each
    attribute, the identity attributes it feeds, each field of its provisioning policies in plain
    words with where its value comes from, attribute synchronization, correlation, lifecycle
    actions on its accounts, access profiles and what grants them, and **everything that depends
    on it** (profiles, transforms, other sources' policies, roles, SoD policies, lifecycle states,
    workflows, connector rules, password policies).
  - Checks: those of `sources`, and attributes used but not in the schema, correlation or fields
    on an identity attribute no profile computes, a field that writes back what the source feeds,
    accounts no lifecycle state disables. `--source` chooses the sources; `--from` reads a
    snapshot (exported files without identity profiles skip the checks that need them). The demo
    includes the report.
- The maps of `lifecycle` and `source-doc` share one drawing engine. Two arrows between the same
  boxes now run side by side, and the numbers of the arrows no longer overlap.
- `mappings` and `transforms` now see the account attributes read by the variables of a Velocity
  (`static`) transform. Exports with a mapping or a role criterion of an unexpected shape no longer
  stop the reports.
- Tested on Python 3.10 to 3.15. Every week, even without a change, the tests run with the
  latest release of every dependency, and `pip-audit` checks them for known vulnerabilities.

## [0.7.0] - 2026-11-26

- `attribute`: a detailed report on one identity attribute or a list of them. For each: its
  definition (settings, and how each identity profile computes it, with the transform tree),
  everything that uses it (other mappings, transforms, provisioning policies, role and dimension
  criteria, segments, account and manager correlation, workflows), and the quality of its values
  over the identities: fill rate by profile, distinct values, variants of the same value,
  placeholders, rare values, duplicates of identifiers, dates that cannot be read, invalid e-mail
  addresses, values that are not a lifecycle state.
- Fixed: `externals` read no non-employee record when the records API did not know the first id it
  tried (HTTP 400 "Referenced sourceId was not found"), so every account of the source was to
  review. It now tries the non-employee source id and the ISC source id, with and without dashes,
  and finds the non-employee source by name when the ids do not match. The hint about
  `idn:nelm:read` is given only when the token is refused (HTTP 401 or 403).
- Fixed: `externals` took the sources of SailPoint Non-Employee Risk Management (NERM), a separate
  product, for non-employee sources and looked for their records in vain. They are now analysed
  with their account attribute `endDate` (or `--account-attribute`); their accounts to delete are
  deleted in NERM (delete or end the profile), so they are not in the `iscr-clean` plan.

## [0.6.1] - 2026-11-19

- `externals`: the end dates decide. An account is now *to delete* when its end date and its
  identity's are both at least `--days` days past, the identity profile is built from the source
  and the deletion can be done. What the deletion leaves behind (enabled accounts on other sources,
  owned objects, people managed, a lifecycle state that is not a leaver state) is shown as warnings
  instead of making the account *to review*; `--strict` brings back the former behaviour. The new
  *Left uncorrelated* sheet lists the accounts on other sources of the identities to delete, and
  `iscr-clean` says how many enabled ones it left uncorrelated.
- `externals`: a non-employee record is also found by its id or by the account's `accountName`
  attribute, and an account that matches several records is never guessed. The report says when
  the records could not be read (the token needs `idn:nelm:read`), how many were read, and how many
  accounts match none.

## [0.6.0] - 2026-11-19

- `externals`: externals who left. It lists the accounts of non-employee and delimited file sources
  whose end date is at least `--days` days past, and checks each against its identity: its end
  date, lifecycle state and identity profile, its accounts on other sources, the objects it owns
  and the identities it manages. Each account is *to delete*, *to review* (with the reasons) or
  *left recently*. The accounts to delete are written to a plan (`.plan.json`). Dates are read in
  ISO 8601, yyyyMMdd, dd/MM/yyyy or MM/dd/yyyy; a date that reads both ways is never guessed
  (`--date-format`).
- `iscr-clean`: a new, separate command, and the only one that changes a tenant.
  `iscr-clean externals PLAN --env NAME` checks every account of a reviewed plan again and lists
  what it would delete. With `--apply` and a typed confirmation, it saves a backup, deletes the
  non-employee records (ISC then deletes the accounts and identities) or the accounts of delimited
  file sources, and writes each result to an audit file. It refuses a plan of another tenant or
  older than `--max-age` days, and more than `--max` accounts in one run. `isc-reporter` (`iscr`)
  itself stays read-only, and a test checks that no other module calls a write endpoint.
- `migration`: everything that depends on the source to replace, with what to do for each object.
  - `--new-source` is now optional: when the new source is not chosen yet, the report lists the
    impacts and the attributes in use, without drafts.
  - *Impacts* replaces the *Criteria* sheet and adds the roles and dimensions that grant access of
    the old source, its access profiles, SoD policies on its entitlements, lifecycle states,
    provisioning policies of the other sources, workflows and connector rules that name it, the
    rules it runs and password policies. Its columns *Criterion* and *All criteria* are now *Where*
    and *Definition*. The objects are no longer repeated in the *Checks* sheet.
  - New sheets: *Overview* (what to do by type of object), *Identity attributes* (those computed
    from the old source and what uses them) and *Old source* (its configuration to recreate).
  - New checks: *Old source not found*, *New source not chosen*.
- Fixed: `migration` wrote the lifecycle states of a snapshot into the identity profile drafts.
- Fixed: `migration --from` missed the role criteria reading a source that no profile is
  authoritative on, when the export has no schema for it.

## [0.5.0] - 2026-11-02

- `sources`: status and capabilities of every source, one line each. It shows:
  - health and the status of the virtual appliance cluster;
  - how ISC provisions the source: its connector, a service desk integration, manual work items, or
    nothing for an authoritative source it only reads;
  - its features, provisioning policies, account and manager correlation, attribute synchronization
    and aggregation schedule;
  - the last account aggregation, the accounts and the uncorrelated accounts.

  Checks flag sources and clusters in error, failed or old aggregations, a missing schedule or
  correlation, uncorrelated accounts, high delete thresholds and sources that can provision without
  an account create policy. `--source` selects sources by name, and `--quick` reads only the source
  list. The connection settings of the sources are left out.

- `analyze-before-sync`: `--exclude` and `--exclude-file` leave out the attributes that will never
  be synchronised: account or identity attribute names, with `*` and `?` as wildcards, or
  `IDENTITY=ACCOUNT` pairs. They are neither compared nor counted in the verdict, and are listed in
  the new *Excluded* sheet; a name that matches nothing is reported.

- `transforms`: optimization plan for the whole tenant. The new *Optimization plan* sheet lists
  the suggestions in the order to apply them, with their effect, and the number of custom named
  transforms now and after the plan. *Cost by profile* counts the transform steps each identity
  profile runs for one identity and for all its identities, now and with the optimized drafts.
  New checks: `requiresPeriodicRefresh` set on a value that does not change on its own
  (*Performance*), and named transforms that apply the same logic to different inputs, which one
  transform without input can replace (*Same logic*). *Complexity* shows where each named transform
  is used and for how many identities. `requiresPeriodicRefresh` is also read next to the
  attributes of a transform.

- `snapshot`: configuration snapshot. Transforms, identity profiles with their lifecycle states,
  identity attributes, sources with their schemas, provisioning policies and correlation, roles with
  their dimensions, access profiles, segments, connector rules, workflows, SoD policies, governance
  groups and password policies, saved as one JSON file per object. Taken again into the same folder,
  only the files of what changed are rewritten, so the folder can be kept under git as the history of
  the configuration; `snapshot.json` lists the changes since the previous snapshot. Fields that
  change on their own are left out and secrets are replaced by `(redacted)`. `mappings`,
  `transforms` and `migration` run on a snapshot with `--from`; `mappings --from` now takes the
  display names of the identity attributes from the files, and `migration --from` the account schema
  of the sources. Connector rules in exported files are no longer read as transforms.

- `mappings`: lifecycle states. The *Lifecycle states* sheet shows what each state of each profile
  provisions: accounts enabled, disabled or deleted and on which sources, access profiles granted,
  all access removed, who is notified, identities in the state. *Lifecycle by source* shows, per
  source, what each state does to its accounts. New checks: values of the `cloudLifecycleState`
  mapping that are not an enabled state of the profile, leaver states that remove nothing, disabled
  states that still hold identities, unknown sources and access profiles.

- Environments: `env add`, `env list`, `env use`, `env test`, `env remove`. One environment per
  tenant (dev, sandbox, prod...), chosen with `--env` or `ISCR_ENV`, or the current one. The client
  secret is asked for without being shown, checked against the tenant and kept in the credential
  store of the computer (Windows Credential Manager, macOS Keychain, Secret Service), never in a
  file. The `SAIL_*` variables still work, for pipelines. New dependency: `keyring`.
- `config.json` is no longer recommended: it is still read, with a warning, and will be removed.
  `env import config.json --name <name> --delete` moves its credentials into an environment.

- `transforms`: transform analysis with optimized drafts. Every named transform, identity profile
  mapping and provisioning policy field is checked against SailPoint's transform guidance: broken
  references and loops, lookups without default, identity attributes read within profile mappings,
  a transform reading one source used by profiles of other sources, comparisons with `now` not
  refreshed, missing fallbacks, duplicates, copies and repeated blocks, needless steps, unused and
  complex transforms, rules and Velocity logic. The `optimized` folder holds the rewritten transforms,
  profiles and policies for the changes that give the same result, with `changes.csv` and
  `delete.csv`. Offline with `--from`.

## [0.4.1] - 2026-10-29

- Fixed: `mappings` stopped with `KeyError: 't:?'` when a reference transform has no `id`. Such a
  reference is now shown as *(reference without id)*, a transform that cannot be found, and the
  *Checks* sheet flags it (*Reference without id*). Transforms whose attributes are not an object no
  longer stop the report either.
- The SDK's warnings about values it does not know yet (new source features, for example) are no
  longer printed.

## [0.4.0] - 2026-10-29

- `role-impact`: what enabling a role would do. The identities its membership criteria select (or
  its identity list), the entitlements ISC would provision to them and the accounts it would
  create, who would lose the role, who has it outside the criteria, and who holds all of its access
  without matching. `--from` tests a draft role with new criteria before it is saved.
- `identity-profiles` is renamed `mappings`. `identity-profiles` and `profiles` still work, with a
  warning, and will be removed in a future version. The reports are named `mappings_<date>` and
  titled *Identity attribute mappings*.
- `mappings`: dependencies between named transforms. The new *Transform dependencies* sheet draws,
  for each identity attribute that uses a named transform, the tree of what it depends on: the
  transforms it calls, and the identity attributes they read, computed in turn by other transforms.
  The named transforms that nothing uses are listed too. The *Transforms* sheet lists every named
  transform, used or not, with what it depends on; the PDF has the same trees.
- `mappings`: interactive map in `mappings.html`, a page that works offline. Every named transform
  and the identity attributes that link them, each one after what it depends on; selecting one
  lights up its whole chain. Step-by-step diagrams of each identity attribute and named transform,
  with zoom, folding, search and SVG export. Written by default with the Excel and PDF files
  (`--format`).
- `demo` also writes the role enablement impact and `mappings.html`, and its named transforms now
  depend on each other.

## [0.3.0] - 2026-10-29

- `iscr`: a short name for the command. `iscr <command>` and `python -m iscr <command>` work like
  `isc-reporter <command>` and `python -m isc_reporter <command>`, which keep working.
- `profiles` is renamed `identity-profiles`. The old name still works, with a warning, and will be
  removed in a future version.
- `leavers`: identities in a leaver lifecycle state that still have enabled accounts, with the cause
  for each account (the lifecycle state should have disabled it, or does not cover its source),
  days since leaving and a grace period, by source and by lifecycle state.
- `migration`: new *Criteria* sheet. Role and dimension membership criteria, segment visibility,
  and account and manager correlation of the sources that use an identity attribute computed from
  the old source, or that read the old source itself, with the action for each. Account attributes
  of the old source used by these criteria are added to `attribute-mapping.csv`. Read from the
  tenant, or from the export with `--from`.
- `analyze-before-sync`: when nothing can be compared, the error now says which policies the source
  has and what each field does instead of copying an identity attribute.
- Fixed: values from the SDK's string enums (role criteria key types, for example) were passed on
  as enum objects, whose text form is `Type.VALUE`; they are now plain values.
- Fixed: `migration` matches the attribute mapping case-insensitively when it is given in code (the
  demo's `managerId` mapping was ignored).
- `demo` also writes the attribute synchronization forecast, from fictional Active Directory
  accounts.
- README reorganised for people discovering the project: use cases, commands with their maturity,
  a quick start, and safety, permissions and privacy first. Images and links now also work on PyPI.
- `docs/permissions.md`: the endpoints, scopes and user levels each command needs.
- `ROADMAP.md` and `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1).

## [0.2.0] - 2026-10-28

- `analyze-before-sync` (alias `analyzebeforesync`): forecast the bulk updates ISC could send to the
  target if attribute synchronization is enabled on a source, from its provisioning policy (and
  optional `--map` / `--map-file` attribute pairs).

## [0.1.1] - 2026-10-27

- `profiles`: for every identity attribute, where it is used: other mappings, named transforms and
  source provisioning policies (new *Attribute usage* and *Usage detail* sheets, *Also used in* column).

## [0.1.0] - 2026-10-27

First public version.

- `search`: reports on any search index, one line per object with nested access consolidated,
  summary charts, optional per-item detail, saved report definitions.
- `campaigns`: certification campaign dashboard (progress, decisions by access type, reviewers,
  overdue certifications, reviewed items).
- `changes`: identity attribute changes with old and new values over a period.
- `profiles`: identity profile mapping documentation with checks.
- `migration`: source replacement impact analysis with draft JSON.
- `demo`: every report from fictional data.
