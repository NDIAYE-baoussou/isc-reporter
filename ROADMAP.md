# Roadmap

isc-reporter aims to be the toolkit a SailPoint ISC engineer can try in demo mode, trust on a real
tenant, and extend. This page gives the direction, not dates. Comments and ideas are welcome in
the [issues](https://github.com/NDIAYE-baoussou/isc-reporter/issues).

## Done

- **Reports**: search, certification campaigns, identity attribute changes, the status and
  capabilities of the sources (health, how ISC provisions them, last aggregation), identity
  attribute mappings with where each attribute is used and how the named transforms depend on
  each other (trees and an interactive map), a map of the lifecycle states of each identity profile
  with the condition of each transition and what uses the states, the documentation of every source
  with a map of the source landscape and the data flow of each source, the documentation of every
  workflow with a map of its steps, leavers who still have access.
- **Configuration checks**: transform analysis (broken, risky, repeated or needlessly complex
  transforms) with optimized drafts that give the same result, and an optimization plan for the
  whole tenant: fewer named transforms, fewer transform steps per identity.
- **Configuration history**: snapshots of the configuration, one JSON file per object, secrets
  redacted, that only change when the configuration does, to keep under git; reports run on them
  offline.
- **Change impact**: source migration analysis, with every object that depends on the source and
  what to do, even before the new source is chosen, and draft JSON; attribute synchronization
  forecast; role enablement impact.
- **Clean-up**: externals who left (non-employee and delimited file sources), with what would be
  left behind if they were deleted, and `iscr-clean`, a separate command that deletes only what a
  reviewed plan lists, after checking it again.
- **Trust**: read-only by design (only the separate `iscr-clean` deletes, from a reviewed plan),
  client secrets kept in the credential store of the computer (one environment per tenant), a demo
  of every command on fictional data, tests that need no tenant, continuous integration, automated
  releases to PyPI, a security policy, and the permissions of each command.

## Next: findings and JSON output

- One format for every finding, whichever command produces it: check id, severity, resource,
  explanation, evidence, recommendation. `mappings`, `migration` and `analyze-before-sync` already
  produce checks; they would share it.
- `--format json`, so results can feed scripts and other tools, and a short summary in the
  terminal.
- An option to end with a failure exit code when a check fails (for example `--fail-on warning`),
  so checks can run in a pipeline.
- Validation of each command on more real tenants, to move it from Beta to Stable.

## Later: a diagnostic toolkit

- More configuration checks: account correlation, lifecycle states, provisioning policies.
- A simple way to add a check (one function, its test and its documentation), so that the
  community can contribute checks without knowing the reporting code.

## Later: operational intelligence

- Compare two snapshots: two environments, such as sandbox and production, or two dates, with
  what to copy from one to the other.
- Compare two runs of a report to see what changed in between.
- Migration readiness assessments.
- Audit evidence packages: the reports with the queries used, the collection time and a manifest.

## How to help

Tell us which of these matters most to you, or take one: open an issue to discuss it first, then
see [CONTRIBUTING.md](CONTRIBUTING.md). Trying a command on your tenant and reporting what you
found is as useful as code.
