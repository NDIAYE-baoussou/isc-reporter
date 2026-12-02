# Permissions

isc-reporter connects with the client ID and secret of a
[personal access token](https://documentation.sailpoint.com/saas/help/common/api_keys.html).
`isc-reporter` (`iscr`) only calls read endpoints: `GET` requests, plus `POST /search/v1`, which
runs a search and changes nothing. `iscr-clean`, a separate command, is the only one that deletes:
see [iscr-clean](#iscr-clean). This page lists, for each command, the API endpoints it calls, the
scopes they require and the user levels allowed to call them.

Save the token as an environment (`isc-reporter env add`): its client secret goes to the credential
store of the computer (Windows Credential Manager, macOS Keychain, Secret Service), not to a file.
`env add` and `env test` only request an access token from `/oauth/token`, which needs no scope.

The scopes and user levels come from SailPoint's API specification
([sailpoint-oss/api-specs](https://github.com/sailpoint-oss/api-specs), `idn/apis/*/paths`), read
on 2026-10-28 (2026-11-02 for those of `sources`, 2026-11-30 for those of `workflow-doc`). SailPoint can change them: the API reference
is authoritative. For every endpoint, the specification also lists the matching `:manage` scope
next to the `:read` one shown here.

## By command

| Command | User levels allowed | Scopes for a token restricted to what the command needs |
| --- | --- | --- |
| `demo`, `types` | no tenant access | none |
| `env add`, `env test` | any (they only request an access token) | none |
| `search` | `ORG_ADMIN`, `CERT_ADMIN`, `REPORT_ADMIN`, `SOURCE_ADMIN`, `SOURCE_SUBADMIN`, `ROLE_ADMIN`, `ROLE_SUBADMIN` | `sp:search:read` |
| `applications` | `ORG_ADMIN` | `idn:app-roles:read`; reading the access profiles of an application needs `idn:app-roles:manage` (the only scope its endpoint accepts): without it, they are left out and the report is still written |
| `campaigns` | `ORG_ADMIN`, `CERT_ADMIN` (also `REPORT_ADMIN` with `--no-summaries` and without `--items`) | `idn:campaign:read`, `idn:campaign-filter:manage` (see below) |
| `changes` | the user levels of `search` (identity history lists none) | `sp:search:read`, `idn:identity-history:read` |
| `sources` | `ORG_ADMIN` | `idn:sources:read`, `idn:provisioning-policy:read`, `idn:attr-sync-source-config:read`, `idn:task-management:read`, `idn:accounts:read`, `idn:remote-client:read` (clusters), `idn:service-desk-integration:read` |
| `onboarding` | `ORG_ADMIN` | `idn:sources:read`, `idn:remote-client:read` (clusters), `idn:service-desk-integration:read`, `idn:app-roles:read`; the access profiles of the applications onboarded need `idn:app-roles:manage`: without it, they are left out and the report is still written |
| `sources --quick` | `ORG_ADMIN` (also `SOURCE_ADMIN`, `SOURCE_SUBADMIN`, without the clusters and service desk integrations) | `idn:sources:read`, `idn:remote-client:read`, `idn:service-desk-integration:read` |
| `mappings` | `ORG_ADMIN` | `idn:identity-profile:read`, `idn:transform:read`, `idn:identity-profile-attribute:read`, `idn:sources:read`, `idn:provisioning-policy:read`, `idn:identity-profile-lifecycle-state:read`, and `sp:search:read` for the names of the access profiles granted by lifecycle states |
| `mappings --from` | no tenant access (reads exported JSON) | none |
| `lifecycle` | `ORG_ADMIN` | `idn:identity-profile:read`, `idn:identity-profile-lifecycle-state:read`, `idn:transform:read`, `idn:identity-profile-attribute:read`, `idn:sources:read`, `idn:provisioning-policy:read`, `idn:role-unchecked:read`, `idn:segment:read`, `sp:workflow:read`, `idn:rule-management-connector:read`, and `sp:search:read` for the names of the access profiles granted by lifecycle states |
| `lifecycle --from` | no tenant access (reads exported JSON or a snapshot) | none |
| `source-doc` | `ORG_ADMIN` | the scopes of `sources`, and `idn:source-schema:read`, `idn:identity-profile:read`, `idn:identity-profile-lifecycle-state:read`, `idn:transform:read`, `idn:identity-profile-attribute:read`, `idn:role-unchecked:read`, `idn:segment:read`, `idn:access-profile:read`, `idn:sod-policy:read`, `sp:workflow:read`, `idn:rule-management-connector:read`, `idn:password-policy:read`, and `sp:search:read` for the names of the access profiles granted by lifecycle states |
| `source-doc --from` | no tenant access (reads exported JSON or a snapshot) | none |
| `workflow-doc` | `ORG_ADMIN` | `sp:workflow:read` (the workflows and the workflow library), `sp:workflow-execution:read` (their recent runs), `idn:sources:read`, `idn:role-unchecked:read`, `idn:access-profile:read`, `idn:workgroup:read`, `sp:forms:read`, `idn:rule-management-connector:read`, `idn:identity-profile-attribute:read`, `idn:identity-profile:read`, `idn:identity-profile-lifecycle-state:read`, and `sp:search:read` for the names of the access profiles granted by lifecycle states |
| `workflow-doc --from` | no tenant access (reads exported JSON or a snapshot) | none |
| `doc` | `ORG_ADMIN` | the scopes of `source-doc`, `mappings`, `lifecycle` and `workflow-doc` (fewer with `--only`); an area whose scopes are missing is left out, the others are written |
| `doc --from` | no tenant access (reads exported JSON or a snapshot) | none |
| `transforms` | `ORG_ADMIN` | `idn:identity-profile:read`, `idn:transform:read`, `idn:sources:read`, `idn:provisioning-policy:read` |
| `transforms --from` | no tenant access (reads exported JSON) | none |
| `migration` | `ORG_ADMIN` | `idn:identity-profile:read`, `idn:identity-profile-lifecycle-state:read`, `idn:transform:read`, `idn:identity-profile-attribute:read`, `idn:sources:read`, `idn:source-schema:read`, `idn:provisioning-policy:read`, `idn:role-unchecked:read`, `idn:access-profile:read`, `idn:segment:read`, `idn:rule-management-connector:read`, `sp:workflow:read`, `idn:sod-policy:read`, `idn:password-policy:read`, `sp:search:read` |
| `migration --from` | no tenant access (reads exported JSON) | none |
| `attribute` | `ORG_ADMIN` | `idn:identity-profile-attribute:read`, `idn:identity-profile:read`, `idn:transform:read`, `idn:sources:read`, `idn:provisioning-policy:read`, `idn:role-unchecked:read`, `idn:segment:read`, `sp:workflow:read`, `sp:search:read`, and `idn:identity-profile-lifecycle-state:read` for `cloudLifecycleState` |
| `leavers` | `ORG_ADMIN` | `idn:identity-profile:read`, `idn:identity-profile-lifecycle-state:read`, `idn:sources:read`, `sp:search:read` |
| `externals` | `ORG_ADMIN` | `idn:nelm:read`, `idn:sources:read`, `idn:accounts:read`, `idn:identity-profile:read`, `idn:identity-profile-lifecycle-state:read`, `sp:search:read` |
| `role-impact` | `ORG_ADMIN`, `ROLE_ADMIN`, `ROLE_SUBADMIN` (`ORG_ADMIN` when the criteria read account attributes) | `idn:role-unchecked:read`, `sp:search:read`, and `idn:accounts:read` when the criteria read account attributes |
| `analyze-before-sync` | `ORG_ADMIN` | `idn:sources:read`, `idn:provisioning-policy:read`, `idn:accounts:read`, `sp:search:read` |
| `analyze-before-sync --only-map` | `ORG_ADMIN`, `SOURCE_ADMIN`, `SOURCE_SUBADMIN` | `idn:sources:read`, `idn:accounts:read`, `sp:search:read` |
| `snapshot` | `ORG_ADMIN` | `idn:transform:read`, `idn:identity-profile:read`, `idn:identity-profile-lifecycle-state:read`, `idn:identity-profile-attribute:read`, `idn:sources:read`, `idn:source-schema:read`, `idn:provisioning-policy:read`, `idn:role-unchecked:read`, `idn:access-profile:read`, `idn:segment:read`, `idn:rule-management-connector:read`, `sp:workflow:read`, `idn:sod-policy:read`, `idn:workgroup:read`, `idn:password-policy:read` (fewer with `--only`) |

`ORG_ADMIN` is the *Admin* user level. A token of an Admin can run every command. For the other
user levels, the column lists those allowed by every endpoint the command calls, where the
specification states them.

**Campaign filters.** For listing campaign filters (the *Filters* sheet of `campaigns`), the
specification lists only `idn:campaign-filter:manage`: there is no read scope for it. The call
itself is a `GET` and changes nothing.

**Provisioning policies in `mappings`.** They are read source by source; a source whose policies
cannot be read is skipped with a warning, and the rest of the report is still produced.

**Assignments in `role-impact`.** When the identities assigned the role cannot be read, they are
taken from the identities' access, without knowing whether the criteria or a request assigned them;
the *Role* sheet says so.

**Lifecycle states in `mappings`.** They are read profile by profile. What cannot be read (the
states of a profile, the source names, the access profile names) is reported in the *Checks* sheet,
with ids instead of names, and the rest of the report is still produced.

**Types in `snapshot`.** Each type is read on its own. A type that cannot be read (for example
without `sp:workflow:read`) is reported, its files from an earlier snapshot are kept, and the other
types are still saved. The same goes for the lifecycle states, schemas, provisioning policies,
correlation and dimensions, read object by object. Give a token only the scopes of the types you
save (`--only`).

**Details in `sources`.** They are read source by source. What the token may not read (for example
the attribute synchronization without `idn:attr-sync-source-config:read`) is listed in the
*Settings* sheet, its columns stay empty, and the rest of the report is still produced. A kind of
call refused with HTTP 401 or 403 is not tried again for the next sources.

**Non-employee records in `externals`.** Without `idn:nelm:read`, the non-employee sources and
records cannot be read: the report says so, the accounts are still analysed with the account
attribute `endDate` (or `--account-attribute`), and none of a non-employee source is to delete.

**Objects in `source-doc`.** The documented sources are read as in `sources` (about seven calls each),
with their schema; the provisioning policies of the other sources are read too, for what they read
from the documented ones. Identity profiles, lifecycle states, roles, segments, access profiles, SoD
policies, workflows, connector rules and password policies are read type by type. What cannot be read
is listed in the *Settings* and *Checks* sheets, and the rest of the documentation is still produced.

**Objects in `workflow-doc`.** The workflows are read in one call, the actions, triggers and operators of the workflow library
in three, and the 20 most recent runs of each documented workflow in one call each. To check that the objects a
workflow names exist, sources, roles, access profiles, governance groups, forms, connector rules, identity attributes,
identity profiles and their lifecycle states are read type by type. What cannot be read is listed in the *Settings* and
*Checks* sheets: the objects of that type are then shown as "not checked", and the rest of the documentation is still
produced. Secrets in the workflows (passwords, tokens, client secrets, keys in URLs) are hidden before anything is written.

**Objects in `doc`.** Each area is read as its own report reads it (`source-doc`, `mappings`, `lifecycle`,
`workflow-doc`), one after the other: what several of them use (identity profiles, transforms, sources) is
read again by each. On a large tenant, take a snapshot and run `doc --from` on it.

**Objects in `lifecycle`.** Lifecycle states are read profile by profile, and provisioning policies
source by source; roles, segments, workflows and connector rules are read type by type. What cannot be
read is listed in the *Settings* and *Checks* sheets, its uses of the states are missing from *Used
by*, and the rest of the report is still produced. Account correlation is not read.

**Objects in `attribute`.** Roles, segments, the correlation of each source and workflows are read type by type: a
type that cannot be read is listed in the *Settings* sheet, and its uses are missing from *Used by*.

**Objects in `migration`.** Each type of object is read on its own. A type that cannot be read (for
example without `idn:sod-policy:read`) is reported in the *Checks* sheet and shown as *not analysed*
in the *Overview* sheet, and the rest of the analysis is still produced.

## iscr-clean

`iscr-clean externals` first runs the analysis of `externals` again, with the plan's settings: it
needs the scopes of `externals`. With `--apply`, it also exports the non-employees of each
non-employee source involved, as a backup, and deletes:

| Endpoint | What it deletes | Scope | User levels in the specification |
| --- | --- | --- | --- |
| `GET /non-employee-sources/v1/{id}/non-employees/download` | nothing: the backup of a non-employee source, before deleting | `idn:nelm:read` | not stated |
| `DELETE /non-employee-records/v1/{id}` | a non-employee record; ISC deletes its account and, on the source the identity profile is built from, the identity | `idn:nelm:manage` | not stated |
| `DELETE /accounts/v1/{id}` | an account of a delimited file source (the only type this endpoint accepts), in ISC only: not in the file | `idn:accounts:manage` | `ORG_ADMIN`, `SOURCE_ADMIN`, `SOURCE_SUBADMIN` |

Give `iscr-clean` its own environment (`iscr env add clean-prod ...`), with a token that has these
scopes, and keep the token of `iscr` read-only. A token without the delete scope stops `iscr-clean`
at the first refusal (HTTP 401 or 403), with nothing else deleted.

## By endpoint

| Endpoint | Used by | Scope | User levels in the specification |
| --- | --- | --- | --- |
| `POST /search/v1` | `search`, `attribute`, `changes`, `analyze-before-sync`, `leavers`, `externals`, `role-impact`, `mappings` (access profile names), `migration` (entitlements of the old source) | `sp:search:read` | `ORG_ADMIN`, `CERT_ADMIN`, `REPORT_ADMIN`, `SOURCE_ADMIN`, `SOURCE_SUBADMIN`, `ROLE_ADMIN`, `ROLE_SUBADMIN` |
| `GET /historical-identities/v1/{id}/events` | `changes` | `idn:identity-history:read` | not stated |
| `GET /campaigns/v1` | `campaigns` | `idn:campaign:read` (or `idn:campaign-report:read`) | `ORG_ADMIN`, `CERT_ADMIN`, `REPORT_ADMIN` |
| `GET /certifications/v1` | `campaigns` | `idn:campaign:read` | not stated |
| `GET /certifications/v1/{id}/decision-summary` | `campaigns` (not with `--no-summaries`) | `idn:campaign:read` | `ORG_ADMIN`, `CERT_ADMIN` |
| `GET /certifications/v1/{id}/access-review-items` | `campaigns --items` | `idn:campaign:read` | `ORG_ADMIN`, `CERT_ADMIN` |
| `GET /campaign-filters/v1` | `campaigns` | `idn:campaign-filter:manage` | not stated |
| `GET /identity-profiles/v1` | `mappings`, `attribute`, `transforms`, `migration`, `leavers`, `externals`, `workflow-doc`, `snapshot` | `idn:identity-profile:read` | `ORG_ADMIN`, `API` |
| `GET /transforms/v1` | `mappings`, `attribute`, `transforms`, `migration`, `snapshot` | `idn:transform:read` | `ORG_ADMIN` |
| `GET /identity-attributes/v1` | `mappings`, `attribute`, `migration`, `workflow-doc`, `snapshot` | `idn:identity-profile-attribute:read` | not stated |
| `GET /sources/v1` | `mappings`, `attribute`, `transforms`, `migration`, `analyze-before-sync`, `leavers`, `externals`, `workflow-doc`, `snapshot`, `sources`, `onboarding` | `idn:sources:read` | `ORG_ADMIN`, `SOURCE_ADMIN`, `SOURCE_SUBADMIN`, `ROLE_SUBADMIN` |
| `GET /sources/v1/{sourceId}/schemas` | `migration`, `snapshot` | `idn:source-schema:read` | `ORG_ADMIN`, `SOURCE_ADMIN`, `SOURCE_SUBADMIN` |
| `GET /sources/v1/{sourceId}/provisioning-policies` | `mappings`, `attribute`, `transforms`, `migration`, `analyze-before-sync`, `snapshot`, `sources` | `idn:provisioning-policy:read` | `ORG_ADMIN` |
| `GET /identity-profiles/v1/{identity-profile-id}/lifecycle-states` | `leavers`, `attribute` (`cloudLifecycleState`), `externals`, `mappings`, `migration`, `workflow-doc`, `snapshot` | `idn:identity-profile-lifecycle-state:read` | `ORG_ADMIN` |
| `GET /sources/v1/{id}/correlation-config` | `migration`, `attribute`, `snapshot`, `sources` | `idn:sources:read` | `ORG_ADMIN`, `SOURCE_ADMIN`, `SOURCE_SUBADMIN` |
| `GET /roles/v1` | `migration`, `attribute`, `role-impact`, `workflow-doc`, `snapshot` | `idn:role-unchecked:read` (or `idn:role-checked:read`) | `ORG_ADMIN`, `ROLE_ADMIN`, `ROLE_SUBADMIN` |
| `GET /roles/v1/{roleId}/dimensions` | `migration`, `attribute`, `snapshot` (dynamic roles) | `idn:role-unchecked:read` (or `idn:role-checked:read`) | `ORG_ADMIN`, `ROLE_ADMIN`, `ROLE_SUBADMIN` |
| `GET /roles/v1/{id}/assigned-identities` | `role-impact` | `idn:role-unchecked:read` (or `idn:role-checked:read`) | not stated |
| `GET /segments/v1` | `migration`, `attribute`, `snapshot` | `idn:segment:read` | `ORG_ADMIN` |
| `GET /access-profiles/v1` | `migration`, `workflow-doc`, `snapshot` | `idn:access-profile:read` | `ORG_ADMIN`, `ROLE_ADMIN`, `ROLE_SUBADMIN`, `SOURCE_ADMIN` |
| `GET /connector-rules/v1` | `migration`, `workflow-doc`, `snapshot` | `idn:rule-management-connector:read` | `ORG_ADMIN` |
| `GET /workflows/v1` | `migration`, `attribute`, `workflow-doc`, `snapshot` | `sp:workflow:read` | `ORG_ADMIN` |
| `GET /workflow-library/v1/actions`, `/triggers`, `/operators` | `workflow-doc` (names and descriptions of the actions and triggers) | `sp:workflow:read` | not stated (triggers: `ORG_ADMIN`, `SOURCE_ADMIN`, `SOURCE_SUBADMIN`) |
| `GET /workflows/v1/{id}/executions` | `workflow-doc` | `sp:workflow-execution:read` | `ORG_ADMIN` |
| `GET /form-definitions/v1` | `workflow-doc` | `sp:forms:read` | `ORG_ADMIN` |
| `GET /sod-policies/v1` | `migration`, `snapshot` | `idn:sod-policy:read` | `ORG_ADMIN`, `SOD_POLICY_ADMIN` |
| `GET /workgroups/v1` | `workflow-doc`, `snapshot` | `idn:workgroup:read` | `ORG_ADMIN` |
| `GET /source-apps/v1/all` | `applications`, `onboarding` | `idn:app-roles:read` | `ORG_ADMIN` |
| `GET /source-apps/v1/{id}/access-profiles` | `applications` (when access profile fields are chosen, or with `--expand access-profiles`), `onboarding` (the applications created in the period or on a source created in the period) | `idn:app-roles:manage` | not stated |
| `GET /password-policies/v1` | `migration`, `snapshot` | `idn:password-policy:read` | not stated |
| `GET /accounts/v1` | `analyze-before-sync`, `externals`, `role-impact` (account criteria), `sources` (counts only, with `count=true`) | `idn:accounts:read` | `ORG_ADMIN`, `SOURCE_ADMIN`, `SOURCE_SUBADMIN`, `HELPDESK` |
| `GET /non-employee-sources/v1` | `externals` | `idn:nelm:read` | `ORG_ADMIN` |
| `GET /non-employee-records/v1` | `externals` (filtered on the source) | `idn:nelm:read` | not stated |
| `GET /sources/v1/{sourceId}/schedules` | `sources` | `idn:sources:read` | `ORG_ADMIN`, `SOURCE_ADMIN`, `SOURCE_SUBADMIN` |
| `GET /sources/v1/{id}/attribute-sync-config` | `sources` (sources that can provision) | `idn:attr-sync-source-config:read` (experimental API) | `ORG_ADMIN`, `HELPDESK` |
| `GET /task-status/v1` | `sources` (last account aggregation) | `idn:task-management:read` | `ORG_ADMIN`, `HELPDESK`, `CERT_ADMIN`, `REPORT_ADMIN`, `ROLE_ADMIN`, `ROLE_SUBADMIN`, `SOURCE_ADMIN`, `SOURCE_SUBADMIN` |
| `GET /managed-clusters/v1` | `sources`, `onboarding` | `idn:remote-client:read` | `ORG_ADMIN` |
| `GET /service-desk-integrations/v1` | `sources`, `onboarding` | `idn:service-desk-integration:read` | `ORG_ADMIN` |

## Load on the tenant

- Searches are paged with `searchAfter`, so results beyond 10,000 are complete.
- Throttled calls (HTTP 429), gateway errors and network errors are retried (6 attempts in all),
  after the delay given by the `Retry-After` header, or with an increasing delay.
- Some commands make one call per object. `changes` reads the history of each modified identity,
  and `campaigns` reads each certification's decision summary (and its items with `--items`).
  `analyze-before-sync` reads every account of the source, then runs one search per 100 of the
  identities they belong to. `migration` reads the correlation and provisioning policies of each
  source, the lifecycle states of each identity profile and the dimensions of each dynamic role, one
  call each, and the entitlements of the old source with a search. `snapshot` reads the schemas, provisioning policies and
  correlation of each source, the lifecycle states of each identity profile and the dimensions of
  each dynamic role, one call each. `externals` reads every account (and non-employee record) of
  each source, in pages of 250, then one search per 100 identities whose account ended, and one per
  100 of them that manage others. `sources` makes up to seven calls per source (provisioning
  policies, schedule, correlation, attribute synchronization, last aggregation and two account
  counts), one with `--quick`. `attribute` reads every identity matching `--query` (all by default), only the fields it needs, in pages of 250, and the provisioning policies and correlation of each source. `role-impact` reads every identity matching `--query` (all
  by default) with its access, in pages of 250, and every account of the sources its account
  criteria read. `workflow-doc` reads the recent runs of each workflow it documents, one call each.
  Narrow large tenants with each command's options (`--query`, `--max-identities`, `--campaign`,
  `--no-summaries`...).
