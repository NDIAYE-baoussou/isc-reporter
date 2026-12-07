"""``isc-reporter`` command line."""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import time
import warnings

from isc_reporter import __version__
from isc_reporter.csvio import output_path
from isc_reporter.errors import UsageError
from isc_reporter.logs import setup_logging

log = logging.getLogger("isc_reporter")
USAGE_CHOICES = ("CREATE", "UPDATE", "ENABLE", "DISABLE")


def _connect(args):
    from isc_reporter.client import connect

    isc = connect(args.config, args.env)
    log.info("Connected to %s%s", isc.base_url, f" ({isc.origin})" if getattr(isc, "origin", "") else "")
    return isc


def _base(args, stem: str) -> str:
    """Output path without extension: --output, or <output-dir>/<stem>_<timestamp>."""
    base = args.output or output_path(args.output_dir, stem, "")
    return os.path.splitext(base)[0] if base.lower().endswith((".xlsx", ".pdf", ".csv")) else base


def _list(value: str | None) -> list[str] | None:
    return [part.strip() for part in value.split(",") if part.strip()] if value else None


# -- search ---------------------------------------------------------------------------


def _search(args) -> int:
    from isc_reporter import reporting
    from isc_reporter.search import search_all

    definition = reporting.load_definition(args.definition) if args.definition else {}
    type_name = args.type or definition.get("type")
    if not type_name:
        raise UsageError("give a report type (see 'isc-reporter types') or --definition")
    report_type = reporting.report_type(type_name)
    query = args.query or definition.get("query") or report_type.default_query
    limit = args.limit if args.limit is not None else definition.get("limit")

    isc = _connect(args)
    log.info("Searching %s: %s", report_type.index, query)
    docs = search_all(isc, report_type.index, query, sort_field=report_type.sort_field,
                      max_results=limit + 1 if limit else None,
                      progress=lambda n: n % 2500 == 0 and log.info("%d results so far", n))
    truncated = bool(limit) and len(docs) > limit
    docs = docs[:limit] if limit else docs
    log.info("%d result(s)%s", len(docs), " (limit reached)" if truncated else "")
    report = reporting.build(report_type, docs, query=query, title=args.title or definition.get("title", ""),
                             columns=_list(args.columns) or definition.get("columns"),
                             group_by=_list(args.group_by) or definition.get("group_by"),
                             expand=args.expand or definition.get("expand"), origin=isc.base_url,
                             truncated=truncated)
    _write_report(report, _base(args, f"search-{report_type.name}"), args)
    return 0


def _write_report(report, base: str, args) -> None:
    """A search-like report in the formats asked for."""
    from isc_reporter import report_writers

    for fmt in dict.fromkeys(args.format):
        if fmt == "xlsx":
            log.info("Excel: %s", report_writers.write_xlsx(report, base + ".xlsx"))
        elif fmt == "pdf":
            log.info("PDF: %s", report_writers.write_pdf(report, base + ".pdf", args.pdf_max_rows))
        else:
            for path in report_writers.write_csv(report, base + ".csv"):
                log.info("CSV: %s", path)


def _applications(args) -> int:
    from isc_reporter import applications

    isc = _connect(args)
    apps = applications.fetch(isc, args.filter, args.name)
    log.info("%d application(s) read", len(apps))
    if args.list_fields:
        rows = applications.available_fields(apps)
        width = max(len(path) for path, _, _ in rows)
        print(f"{'Field':<{width}}  {'Column':<32} What it is")
        for path, header, what in rows:
            print(f"{path:<{width}}  {header:<32} {what}")
        print("\nChoose them with --columns, comma-separated, e.g. --columns "
              "name,owner.name,accessProfileCount")
        return 0
    if not apps:
        raise UsageError("no application matches" if args.filter or args.name else "no application in the "
                                                                                   "tenant")
    columns, group_by = _list(args.columns), _list(args.group_by)
    notes: list[str] = []
    if applications.needs_access_profiles(columns, group_by, args.expand):
        log.info("Reading the access profiles of %d application(s): one call each", len(apps))
        notes = applications.add_access_profiles(isc, apps)
        for note in notes:
            log.warning("%s", note)
    for path in applications.unknown_fields((columns or []) + (group_by or []), apps):
        log.warning("No application has the field '%s': see --list-fields", path)
    report = applications.build(apps, columns=columns, group_by=group_by, expand=args.expand,
                                title=args.title or "", origin=isc.base_url,
                                query=applications.query_text(args.filter, args.name), notes=notes)
    _write_report(report, _base(args, "applications"), args)
    return 0


def _types(args) -> int:
    from isc_reporter.reporting import REPORT_TYPES

    for report_type in REPORT_TYPES.values():
        expands = ", ".join(report_type.expands) or "-"
        print(f"{report_type.name:<20} index {report_type.index:<18} {report_type.description}")
        print(f"{'':<20} --expand: {expands}")
    print("\nAny other search index can be given as the type, with --columns to choose the fields.")
    return 0


# -- certification campaigns ------------------------------------------------------------


def _campaigns(args) -> int:
    from isc_reporter import certification_reports as reports

    if args.since:
        from datetime import date

        try:
            date.fromisoformat(args.since)
        except ValueError as exc:
            raise UsageError(f"--since {args.since!r} must look like YYYY-MM-DD") from exc
    isc = _connect(args)
    data = reports.fetch(isc, campaigns=args.campaign, statuses=args.status, since=args.since,
                         summaries=not args.no_summaries, items=args.items)
    if not data.campaigns:
        raise UsageError("no campaign matches the selection")
    scope = [f"status: {', '.join(args.status)}" if args.status else "all statuses"]
    if args.campaign:
        scope.append(f"campaigns: {', '.join(args.campaign)}")
    if args.since:
        scope.append(f"created since {args.since}")
    data.scope, data.origin = "; ".join(scope), isc.base_url
    title = args.title or "Certification campaigns report"
    base = _base(args, "campaigns")
    for fmt in dict.fromkeys(args.format):
        if fmt == "xlsx":
            log.info("Excel: %s", reports.write_xlsx(data, base + ".xlsx", title))
        else:
            log.info("PDF: %s", reports.write_pdf(data, base + ".pdf", title, args.pdf_max_rows))
    return 0


# -- identity attribute changes ----------------------------------------------------------


def _changes(args) -> int:
    from isc_reporter import attribute_history as history

    start, end = history.period(args.days, args.since)
    isc = _connect(args)
    data = history.fetch(isc, start, end, _list(args.attributes), args.query or "", args.max_identities,
                         _list(args.exclude))
    data.origin = isc.base_url
    title = args.title or "Identity attribute changes"
    base = _base(args, "identity-changes")
    for fmt in dict.fromkeys(args.format):
        if fmt == "xlsx":
            log.info("Excel: %s", history.write_xlsx(data, base + ".xlsx", title))
        elif fmt == "pdf":
            log.info("PDF: %s", history.write_pdf(data, base + ".pdf", title, args.pdf_max_rows))
        else:
            for path in history.write_csv(data, base):
                log.info("CSV: %s", path)
    return 0


# -- sources --------------------------------------------------------------------------------


def _sources(args) -> int:
    from isc_reporter import source_status

    isc = _connect(args)
    data = source_status.fetch(isc, args.source, args.quick, args.stale_days)
    for pattern in data.unmatched:
        log.warning("--source %s matches no source", pattern)
    if not data.sources:
        raise UsageError("no source to report on" + (" matches --source" if args.source else ""))
    for note in data.notes:
        log.warning("%s", note)
    result = source_status.analyse(data)
    base = _base(args, "sources")
    for fmt in dict.fromkeys(args.format):
        path = base + "." + fmt
        if fmt == "xlsx":
            source_status.write_xlsx(path, result, args.title or "")
        elif fmt == "pdf":
            source_status.write_pdf(path, result, args.title or "", args.pdf_max_rows)
        else:
            source_status.write_csv(path, result)
        log.info("%s: %s", fmt.upper(), path)
    health = {state: sum(row["Health"] == state for row in result.sources)
              for state in (source_status.HEALTHY, source_status.ERROR)}
    log.info("%d source(s): %d healthy, %d in error, %d provisioned by their connector; %d warning(s)",
             len(result.sources), health[source_status.HEALTHY], health[source_status.ERROR],
             sum(row["Provisioning"] == source_status.CONNECTOR for row in result.sources), result.warnings)
    return 0


def _day(value: str | None, option: str):
    """The date of a YYYY-MM-DD option, or None."""
    if not value:
        return None
    from datetime import date

    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise UsageError(f"{option} {value!r} must look like YYYY-MM-DD") from exc


def _onboarding(args) -> int:
    from isc_reporter import onboarding

    current, previous = onboarding.periods(args.months, _day(args.since, "--since"),
                                           _day(args.until, "--until"))
    mapping = onboarding.read_mapping(args.mapping)
    log.info("Period: %s, compared with %s", current.text(), previous.text())
    isc = _connect(args)
    data = onboarding.fetch(isc, current, previous, args.by, access_profiles=not args.no_access_profiles)
    for note in data.notes:
        log.warning("%s", note)
    result = onboarding.analyse(data, mapping)
    base = _base(args, "onboarding")
    for fmt in dict.fromkeys(args.format):
        if fmt == "xlsx":
            written = [onboarding.write_xlsx(base + ".xlsx", result, args.title or "")]
        elif fmt == "pdf":
            written = [onboarding.write_pdf(base + ".pdf", result, args.title or "", args.pdf_max_rows)]
        else:
            written = onboarding.write_csv(base, result)
        for path in written:
            log.info("%s: %s", fmt.upper(), path)
    log.info("Onboarded in the period: %d application(s) (%d the period before), %d environment(s) "
             "connected, %d application(s) in progress", len(result.onboarded),
             result.before[onboarding.ONBOARDED], len(result.environments), len(result.in_progress))
    return 0


# -- identity profiles ---------------------------------------------------------------------


def _mappings(args) -> int:
    from isc_reporter import identity_profiles, lifecycle, mappings_html

    if args.command != "mappings":
        log.warning("The '%s' command is now called 'mappings'; the old name will be removed in a future "
                    "version.", args.command)
    if args.source:
        profiles, transforms = identity_profiles.load_files(args.source)
        policies = identity_profiles.load_policies(args.source)
        names = identity_profiles.load_names(args.source)
        origin =", ".join(os.path.basename(os.path.normpath(path)) for path in args.source)
        log.info("Read %d profile(s) and %d transform(s) from files", len(profiles), len(transforms))
    else:
        isc = _connect(args)
        profiles, transforms, names = identity_profiles.fetch(isc)
        policies = identity_profiles.fetch_policies(isc)
        origin = isc.base_url
        log.info("Read %d profile(s), %d transform(s) and %d provisioning policy(ies) from the tenant",
                 len(profiles), len(transforms), len(policies))
    if args.profile:
        wanted = {name.lower() for name in args.profile}
        profiles = [p for p in profiles if p.get("name", "").lower() in wanted]
        missing = wanted - {p.get("name", "").lower() for p in profiles}
        if missing:
            raise UsageError(f"identity profile(s) not found: {', '.join(sorted(missing))}")
    if not profiles:
        raise UsageError("no identity profile to document")
    states = lifecycle.from_files(profiles, args.source) if args.source else lifecycle.fetch(isc, profiles)
    for note in states.notes:
        log.warning("%s", note)
    log.info("%d lifecycle state(s) read", sum(len(found) for found in states.states.values()))
    base = _base(args, "mappings")
    writers = {"xlsx": ("Excel", identity_profiles.write_xlsx), "pdf": ("PDF", identity_profiles.write_pdf),
               "html": ("Diagrams", mappings_html.write_html)}
    for fmt in dict.fromkeys(args.format):
        label, writer = writers[fmt]
        writer(base + "." + fmt, profiles, transforms, names, origin, policies, states=states)
        log.info("%s: %s (%d profile(s))", label, base + "." + fmt,
                 len(profiles))
    return 0


def _transforms(args) -> int:
    from isc_reporter import transform_analysis as analysis

    if args.source:
        profiles, transforms, policies = analysis.load_files(args.source)
        origin = ", ".join(os.path.basename(os.path.normpath(path)) for path in args.source)
    else:
        isc = _connect(args)
        profiles, transforms, policies = analysis.fetch(isc)
        origin = isc.base_url
    log.info("Read %d named transform(s), %d identity profile(s) and %d provisioning polic(ies)",
             len(transforms), len(profiles), len(policies))
    result = analysis.analyse(profiles, transforms, policies, origin)
    folder = args.output or output_path(args.output_dir, "transform-analysis", "")
    analysis.write_outputs(result, folder, args.format, drafts=not args.no_drafts, title=args.title or "")
    log.info("%d finding(s), %d warning(s); %d change(s) in the optimized drafts", len(result.findings),
             result.warnings, len(result.changes))
    log.info("Custom named transforms: %d now, %d after the optimization plan", *result.custom)
    log.info("Analysis%s: %s", "" if args.no_drafts else " and optimized drafts", folder)
    return 0


def _source_with_schema(isc, name: str):
    from isc_reporter.api import call, model_json
    from isc_reporter.query import quote
    from isc_reporter.source_migration import Source

    found = call(isc.sources.list_sources_v1, filters=f"name eq {quote(name)}", limit=2) or []
    if len(found) != 1:
        log.warning("Source %r %s in the tenant: its attributes cannot be checked", name,
                    "not found" if not found else "is ambiguous")
        return Source(name)
    source = found[0]
    schemas = call(isc.sources.get_source_schemas_v1, source_id=source.id, include_types="account") or []
    attributes = [a["name"] for schema in schemas for a in model_json(schema).get("attributes", [])]
    return Source(source.name, source.id, attributes)


def _source_from_files(paths: list[str], name: str):
    """The source *name* of exported files, with its account attributes when the export has its schemas
    (a snapshot does)."""
    from isc_reporter.identity_profiles import iter_objects
    from isc_reporter.source_migration import Source

    for obj in iter_objects(paths):
        if obj.get("name") == name and ("connector" in obj or "connectorAttributes" in obj):
            schemas = [schema for schema in obj.get("schemas") or []
                       if isinstance(schema, dict) and schema.get("name") == "account"]
            if not schemas:
                break
            return Source(name, obj.get("id", ""), [a["name"] for schema in schemas
                                                    for a in schema.get("attributes") or [] if a.get("name")])
    return Source(name)


def _migration(args) -> int:
    from isc_reporter import criteria, identity_profiles, source_migration, source_usage

    if args.source:
        profiles, transforms = identity_profiles.load_files(args.source)
        old = _source_from_files(args.source, args.old_source)
        new = _source_from_files(args.source, args.new_source) if args.new_source else None
        objects = criteria.load_files(args.source)
        source_usage.load_files(args.source, objects)
    else:
        isc = _connect(args)
        profiles, transforms, _ = identity_profiles.fetch(isc)
        old = _source_with_schema(isc, args.old_source)
        new = _source_with_schema(isc, args.new_source) if args.new_source else None
        objects = criteria.fetch(isc)
        source_usage.fetch(isc, objects, profiles, old)
    for note in objects.notes:
        log.warning("%s", note)
    plan = source_migration.analyse(profiles, transforms, old, new,
                                    source_migration.read_attribute_map(args.attribute_map),
                                    in_place=args.in_place, suffix=args.suffix, objects=objects)
    folder = args.output or output_path(args.output_dir, "source-migration", "")
    workbook = source_migration.write_outputs(plan, folder, pdf=not args.no_pdf)
    results = [source_migration._result(info["status"]) for info in plan.attributes.values()]
    to_define = results.count("To define")
    log.info("%d identity profile(s), %d transform(s), %d identity attribute(s) and %d source attribute(s) "
             "impacted; %d attribute(s) still to define", len(plan.profiles), len(plan.transforms),
             len(plan.impacted), len(plan.attributes), to_define)
    log.info("%d other object(s) to change, %d with a warning: see the Overview and Impacts sheets",
             len({(r["Type"], r["Object"]) for r in plan.criteria}),
             len({(r["Type"], r["Object"]) for r in plan.criteria if r["Severity"] == "Warning"}))
    if not plan.chosen:
        log.info("New source not chosen: no draft written; run again with --new-source once it is")
    log.info("Analysis: %s", workbook)
    log.info("%s: %s", "Drafts and attribute-mapping.csv" if plan.chosen else "attribute-mapping.csv", folder)
    return 0


def _sync(args) -> int:
    from isc_reporter import sync_impact

    explicit = sync_impact.merge(sync_impact.parse_maps(args.map), sync_impact.read_map_file(args.map_file))
    patterns = [p for value in args.exclude or [] for p in _list(value) or []]
    patterns += sync_impact.read_exclude_file(args.exclude_file)
    isc = _connect(args)
    source = sync_impact.find_source(isc, args.source)
    ignored: list[dict] = []
    mappings = explicit
    if not args.only_map:
        policies = sync_impact.fetch_policies(isc, source.id)
        found, ignored = sync_impact.policy_mappings(policies, args.usage)
        log.info("%s: %d provisioning polic(ies), %d attribute(s) mapped directly to an identity attribute",
                 source.name, len(policies), len(found))
        mappings = sync_impact.merge(found, explicit)
    compared = len(mappings)
    mappings, ignored, excluded, unmatched = sync_impact.exclude(patterns, mappings, ignored)
    if excluded:
        log.info("Excluded, as never synchronised: %s",
                 ", ".join(dict.fromkeys(row["Account attribute"] for row in excluded)))
    for pattern in unmatched:
        log.warning("--exclude %s matches no attribute of the policy or of --map", pattern)
    if compared and not mappings:
        raise UsageError("every attribute to compare is excluded: nothing left to forecast")
    if not mappings:
        if args.only_map:
            raise UsageError("--only-map needs at least one --map or a --map-file")
        raise UsageError(sync_impact.nothing_to_compare(source.name, policies, args.usage, ignored,
                                                        bool(getattr(source, "authoritative", False))))
    accounts = sync_impact.fetch_accounts(isc, source.id)
    log.info("%d account(s) read from %s", len(accounts), source.name)
    identities = sync_impact.fetch_identities(isc, [a["identityId"] for a in accounts if a.get("identityId")])
    result = sync_impact.analyse(source.name, accounts, identities, mappings, ignored, args.threshold,
                                 excluded)
    base = _base(args, f"sync-impact_{source.name}".replace(" ", "-").replace("/", "-"))
    for fmt in dict.fromkeys(args.format):
        path = base + "." + fmt
        if fmt == "xlsx":
            sync_impact.write_xlsx(path, result, isc.base_url, args.title or "", args.max_details)
        elif fmt == "pdf":
            sync_impact.write_pdf(path, result, isc.base_url, args.title or "", args.max_details,
                                  args.pdf_max_rows)
        else:
            sync_impact.write_csv(path, result)
        log.info("%s: %s", fmt.upper(), path)
    log.info("%s: %d of %d account(s) would be updated (%.1f%%), %d attribute update(s)", result.verdict,
             result.impacted, result.analysed, result.share, sum(s.updates for s in result.stats.values()))
    return 0


def _leavers(args) -> int:
    from isc_reporter import leavers

    if args.grace and not args.date_attribute:
        raise UsageError("--grace needs --date-attribute (the identity attribute holding the departure date)")
    isc = _connect(args)
    data = leavers.fetch(isc, args.states, args.exclude_source, args.include_authoritative,
                         args.date_attribute or "", args.grace)
    for note in data.notes:
        log.warning("%s", note)
    result = leavers.analyse(data)
    base = _base(args, "leavers")
    for fmt in dict.fromkeys(args.format):
        path = base + "." + fmt
        if fmt == "xlsx":
            leavers.write_xlsx(path, result, args.title or "")
        elif fmt == "pdf":
            leavers.write_pdf(path, result, args.title or "", args.pdf_max_rows)
        else:
            leavers.write_csv(path, result)
        log.info("%s: %s", fmt.upper(), path)
    log.info("%d of %d leaver(s) still have %d enabled account(s)", len(result.leavers), result.total,
             len(result.accounts))
    return 0


def _externals(args) -> int:
    from isc_reporter import externals

    if args.days < 0:
        raise UsageError("--days must be 0 or more")
    settings = externals.Settings(args.days, args.account_attribute or "", args.identity_attribute,
                                  args.date_format or "", args.states or [], args.strict)
    isc = _connect(args)
    data = externals.fetch(isc, args.source, settings)
    for note in data.notes:
        log.warning("%s", note)
    result = externals.analyse(data)
    base = _base(args, "externals")
    for fmt in dict.fromkeys(args.format):
        path = base + "." + fmt
        if fmt == "xlsx":
            externals.write_xlsx(path, result, args.title or "")
        elif fmt == "pdf":
            externals.write_pdf(path, result, args.title or "", args.pdf_max_rows)
        else:
            externals.write_csv(path, result)
        log.info("%s: %s", fmt.upper(), path)
    counts = {status: sum(row.status == status for row in result.rows) for status in externals.STATUSES}
    delete, review = counts[externals.TO_DELETE], counts[externals.TO_REVIEW]
    log.info("%d account(s) ended at least %d day(s) ago: %d to delete, %d to review; %d left more recently",
             delete + review, args.days, delete, review, counts[externals.RECENT])
    in_nerm = sum(row.status == externals.TO_DELETE and row.source.kind == externals.NERM
                  for row in result.rows)
    if in_nerm:
        log.info("%d of the accounts to delete are on %s sources: delete or end their profiles in NERM (they "
                 "are not in the iscr-clean plan)", in_nerm, externals.NERM)
    if not delete - in_nerm:
        log.info("Nothing for iscr-clean to delete: no plan written")
        return 0
    path = externals.write_plan(base + ".plan.json", result)
    log.info("Plan: %s. Review it, then check it again with: iscr-clean externals \"%s\" --env <name>  "
             "(nothing is deleted without --apply)", path, path)
    return 0


def _attribute(args) -> int:
    from isc_reporter import attribute_report as report

    if args.top < 1:
        raise UsageError("--top must be 1 or more")
    isc = _connect(args)
    data = report.fetch(isc, args.attributes, args.query, args.max_identities)
    for note in data.notes:
        log.warning("%s", note)
    result = report.analyse(data, args.top)
    base = _base(args, "attribute_" + re.sub(r"[^\w.-]+", "-", "_".join(data.names))[:60].strip("-"))
    for fmt in dict.fromkeys(args.format):
        path = base + "." + fmt
        if fmt == "xlsx":
            report.write_xlsx(path, result, args.title or "")
        elif fmt == "pdf":
            report.write_pdf(path, result, args.title or "", args.pdf_max_rows)
        else:
            report.write_csv(path, result)
        log.info("%s: %s", fmt.upper(), path)
    for row in result.summary:
        log.info("%s: mapped in %s profile(s), used by %d object(s); %d of %d identit(ies) with a value "
                 "(%.0f%%), %d distinct value(s), %d data quality warning(s)", row["Attribute"],
                 row["Mapped in"], row["Used by"], row["Filled"], row["Identities"], 100 * row["Filled %"],
                 row["Distinct values"], row["Warnings"])
    return 0


def _attribute_values(args) -> int:
    from isc_reporter import attribute_values as report

    report.parse(args.attributes)                       # a wrong spelling stops before reading the tenant
    data = report.fetch(_connect(args), args.attributes, args.query, args.max_identities)
    for note in data.notes:
        log.warning("%s", note)
    result = report.analyse(data)
    folder = args.output or output_path(args.output_dir, "attribute-values", "")
    report.write_outputs(result, folder, args.format, args.title or "", args.pdf_max_rows)
    for item in result.found:
        log.info("%s: %d distinct value(s) over %d identit(ies) with a value, %d without; %d to check",
                 item.label, item.distinct, item.with_value, item.without, item.to_check)
    log.info("Values: %s", folder)
    return 0


def _lifecycle(args) -> int:
    from isc_reporter import lifecycle_report as report

    if args.source:
        data = report.load_files(args.source, args.profile)
        log.info("Read %d profile(s) and %d transform(s) from files", len(data.profiles),
                 len(data.transforms))
    else:
        data = report.fetch(_connect(args), args.profile)
    if not data.profiles:
        raise UsageError("no identity profile to document")
    for note in data.notes:
        log.warning("%s", note)
    result = report.analyse(data)
    base = _base(args, "lifecycle")
    for fmt in dict.fromkeys(args.format):
        path = base + "." + fmt
        label = "Word" if fmt == "docx" else fmt.upper()
        log.info("Writing the %s file", label)
        start = time.perf_counter()
        if fmt == "xlsx":
            report.write_xlsx(path, result, args.title or "")
        elif fmt == "pdf":
            report.write_pdf(path, result, args.title or "", args.pdf_max_rows)
        elif fmt == "docx":
            report.write_docx(path, result, args.title or "")
        else:
            report.write_html(path, result, args.title or "")
        log.info("%s: %s (%.1f s)", label, path, time.perf_counter() - start)
    for doc in result.docs:
        log.info("%s: %d lifecycle state(s), %d transition(s)%s", doc.name, len(doc.states),
                 len(doc.transitions), "" if doc.mapping else " (cloudLifecycleState not mapped)")
    warnings = sum(1 for check in result.checks if check["Severity"] == "Warning")
    log.info("%d use(s) of the lifecycle states elsewhere; %d warning(s)", len(result.usages), warnings)
    return 0


def _source_doc(args) -> int:
    from isc_reporter import source_doc as report

    if args.paths:
        data = report.load_files(args.paths, args.source)
    else:
        data = report.fetch(_connect(args), args.source)
    for note in data.notes:
        log.warning("%s", note)
    result = report.analyse(data)
    base = _base(args, "source-doc")
    writers = {"xlsx": report.write_xlsx, "docx": report.write_docx, "html": report.write_html}
    for fmt in dict.fromkeys(args.format):
        path = base + "." + fmt
        if fmt == "pdf":
            report.write_pdf(path, result, args.title or "", args.pdf_max_rows)
        else:
            writers[fmt](path, result, args.title or "")
        log.info("%s: %s", "Word" if fmt == "docx" else fmt.upper(), path)
    for doc in result.docs:
        log.info("%s (%s): feeds %d identity attribute(s), %d account attribute(s) written by ISC, %d "
                 "object(s) depend on it", doc.name, report.ROLES[doc.role][1].lower(), len(doc.inbound),
                 len({row["Account attribute"] for row in doc.outbound}), len(doc.used_by))
    warnings = sum(1 for check in result.checks if check["Severity"] == "Warning")
    log.info("%d source(s) documented, %d flow(s) on the landscape; %d warning(s)", len(result.docs),
             len(result.flows), warnings)
    return 0


def _doc(args) -> int:
    from isc_reporter import config_doc

    doc = config_doc.read(None if args.paths else _connect(args), args.paths, args.only)
    if not any(area.html for area in doc.areas):
        raise UsageError("nothing could be documented: " + " ".join(area.note for area in doc.areas))
    base = _base(args, "configuration")
    path = base if base.lower().endswith(".html") else base + ".html"
    config_doc.write_html(path, doc, args.title or "")
    log.info("HTML: %s", path)
    return 0


def _workflow_doc(args) -> int:
    from isc_reporter import workflow_doc as report

    if args.paths:
        data = report.load_files(args.paths, args.workflow)
    else:
        data = report.fetch(_connect(args), args.workflow)
    for note in data.notes:
        log.warning("%s", note)
    log.info("Reading the steps of %d workflow(s)", len(data.chosen))
    result = report.analyse(data)
    base = _base(args, "workflow-doc")
    writers = {"xlsx": report.write_xlsx, "docx": report.write_docx, "html": report.write_html}
    for fmt in dict.fromkeys(args.format):
        path = base + "." + fmt
        label = "Word" if fmt == "docx" else fmt.upper()
        log.info("Writing the %s file", label)
        start = time.perf_counter()
        if fmt == "pdf":
            report.write_pdf(path, result, args.title or "", args.pdf_max_rows)
        else:
            writers[fmt](path, result, args.title or "")
        log.info("%s: %s (%.1f s)", label, path, time.perf_counter() - start)
    for doc in result.docs:
        log.info("%s (%s%s): %d step(s), acts on %s", doc.name, report.STARTS[doc.kind][1].lower(),
                 "" if doc.enabled else ", disabled", len(doc.steps),
                 ", ".join(dict.fromkeys(target for _, _, _, target in doc.acts)) or "nothing")
    warnings = sum(1 for check in result.checks if check["Severity"] == "Warning")
    log.info("%d workflow(s) documented; %d warning(s)", len(result.docs), warnings)
    return 0


def _role_impact(args) -> int:
    from isc_reporter import role_impact

    if not args.role and not args.source:
        raise UsageError("give the role name, or a role definition with --from")
    role = role_impact.load_role(args.source, args.role) if args.source else None
    isc = _connect(args)
    role = role or role_impact.find_role(isc, args.role)
    data = role_impact.fetch(isc, role, args.query)
    for note in data.notes:
        log.warning("%s", note)
    result = role_impact.analyse(data)
    for operation in result.unsupported:
        log.warning("Criteria operation %s is not evaluated: it never matches in this report", operation)
    base = _base(args, "role-impact_" + re.sub(r"[^\w.-]+", "-", role.get("name", "")).strip("-"))
    for fmt in dict.fromkeys(args.format):
        path = base + "." + fmt
        if fmt == "xlsx":
            role_impact.write_xlsx(path, result, args.title or "")
        elif fmt == "pdf":
            role_impact.write_pdf(path, result, args.title or "", args.pdf_max_rows)
        else:
            role_impact.write_csv(path, result)
        log.info("%s: %s", fmt.upper(), path)
    log.info("%d identit(ies) match the criteria; enabling the role would assign it to %d, provision %d "
             "entitlement(s) and create %d account(s); %d would lose it", result.matching, result.new_members,
             len(result.provisioning), result.new_accounts, result.outcomes[role_impact.LOSES])
    return 0


def _role_analysis(args) -> int:
    from isc_reporter import role_analysis as report

    value_map = report.read_value_map(args.value_map) if args.value_map else None
    if args.paths:
        data = report.load_files(args.paths, args.old_source or "")
    else:
        data = report.fetch(_connect(args), args.query, not args.no_identities, args.old_source or "")
    data.value_map = value_map
    result = report.analyse(data)
    for note in [*data.notes, *result.notes]:
        log.warning("%s", note)
    for operation in result.unsupported:
        log.warning("Criteria operation %s is not evaluated: the roles using it are not counted", operation)
    folder = args.output or output_path(args.output_dir, "role-analysis", "")
    report.write_outputs(result, folder, args.format, args.title or "", args.pdf_max_rows)
    roles = [unit for unit in result.units if unit.kind == "Role"]
    log.info("%d role(s), %d dimension(s): %d attribute(s) and %d value(s) in the criteria, %d value(s) no "
             "identity has", len(roles), len(result.units) - len(roles), len(result.attributes),
             len({(row["Attribute"].lower(), row["Value"].lower()) for row in result.values}),
             len({(row["Attribute"].lower(), row["Value"].lower()) for row in result.not_held}))
    if data.old_source:
        log.info("%d role(s) and dimension(s) read attributes whose values may change with %s",
                 len(result.changing), data.old_source)
    log.info("Optimization: %d role(s) today, %d if every suggestion is applied", len(roles),
             len(roles) - result.saved)
    if value_map is not None:
        log.info("New values: %d value(s) still to define; %d role(s) and dimension(s) to update (drafts in "
                 "%s)", len(result.to_define), len(result.drafts), report.DRAFTS)
    log.info("Analysis and %s: %s", report.MAPPING_FILE, folder)
    return 0


def _snapshot(args) -> int:
    from isc_reporter import snapshot

    isc = _connect(args)
    found = snapshot.fetch(isc, list(dict.fromkeys(args.only or snapshot.KINDS)))
    for note in found.notes:
        log.warning("%s", note)
    if not found.objects:
        raise UsageError("nothing could be read: no snapshot written")
    folder = args.output or os.path.join(args.output_dir, "snapshot-" + snapshot.tenant_name(isc.base_url))
    result = snapshot.write(found, folder)
    for kind, count in result.counts.items():
        changed = result.changed(kind)
        detail = ", ".join(f"{changed[c]} {c}" for c in (snapshot.ADDED, snapshot.CHANGED, snapshot.REMOVED)
                           if changed[c]) if result.since else ""
        log.info("  %-20s %5d%s", snapshot.KINDS[kind].label, count, f"  ({detail})" if detail else "")
    if result.since:
        log.info("%d change(s) since the snapshot of %s", len(result.changes), result.since)
    if result.redacted:
        log.info("%d secret value(s) replaced by %s", result.redacted, snapshot.REDACTED)
    log.info("Snapshot: %s", folder)
    return 0


def _env(args) -> int:
    from isc_reporter import client, environments

    if args.action == "list":
        found = environments.listing()
        if not found:
            print("No environment yet. Add one: "
                  "iscr env add <name> --url https://<tenant>.api.identitynow.com --client-id <client id>")
        for env in found:
            missing = "" if environments.has_secret(env.name) else "   (secret missing on this computer)"
            print(f"{'*' if env.current else ' '} {env.name:<20} {env.base_url:<50} {env.client_id}{missing}")
        return 0
    if args.action == "use":
        env = environments.use(args.name)
        log.info("Current environment: %s (%s)", env.name, env.base_url)
        return 0
    if args.action == "remove":
        environments.remove(args.name)
        log.info("Environment '%s' removed, with its secret in %s", args.name, environments.store_name())
        return 0
    if args.action == "test":
        name = args.name or environments.current()
        if not name:
            raise UsageError("no current environment: give its name, or add one with 'iscr env add'")
        isc = client.open_session(*environments.credentials(name), origin=f"environment '{name}'")
        log.info("Environment '%s': connected to %s", name, isc.base_url)
        return 0
    if args.action == "import":
        base_url, client_id, secret = client.read_config_file(args.file)
    else:
        environments.check_name(args.name)
        base_url, client_id = args.url, args.client_id
        if args.secret_stdin:
            secret = sys.stdin.readline().strip()
        else:
            import getpass

            secret = getpass.getpass(f"Client secret for '{args.name}' (not shown): ").strip()
    if not getattr(args, "no_check", False):
        client.open_session(base_url, client_id, secret)
        log.info("Credentials checked: an access token was obtained from %s", base_url.rstrip("/"))
    is_current = environments.add(args.name, base_url, client_id, secret, make_current=args.use)
    log.info("Environment '%s' saved: %s, client ID %s; the secret is in %s, not in a file", args.name,
             base_url.rstrip("/"), client_id, environments.store_name())
    if is_current:
        log.info("'%s' is the current environment", args.name)
    if args.action == "import":
        if args.delete:
            os.remove(args.file)
            log.info("Deleted %s", args.file)
        else:
            log.warning("Delete %s now: it still holds the client secret in clear text.", args.file)
    return 0


def _demo(args) -> int:
    from isc_reporter import demo

    folder = args.output or os.path.join(args.output_dir, "demo")
    for path in demo.run(folder):
        log.info("Written: %s", path)
    log.info("Sample reports from fictional data are in %s", folder)
    return 0


# -- parser ------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    group = common.add_argument_group("common options")
    group.add_argument("--env", metavar="NAME",
                       help="tenant environment saved with 'iscr env add' (default: ISCR_ENV, the SAIL_* "
                            "environment variables, then the current environment)")
    group.add_argument("--config", metavar="JSON", help="credentials in a JSON file: not recommended, the "
                                                        "secret is in clear text (see 'iscr env import')")
    group.add_argument("--output-dir", default="outputs", help="where reports go (default: outputs)")
    group.add_argument("--log-dir", default="logs", help="daily log files (default: logs; '' to disable)")
    group.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])

    parser = argparse.ArgumentParser(
        prog="isc-reporter",
        description="Reports and change-impact analysis for SailPoint Identity Security Cloud: search, "
                    "certification campaigns, identity attribute history, source status and capabilities, "
                    "onboarding KPIs for management, "
                    "source documentation with data flow maps, workflow documentation with a map of their "
                    "steps, identity attribute mappings and transform "
                    "dependencies, lifecycle state maps, transform analysis with optimized drafts, leavers "
                    "who still have access, externals who left, source migrations, attribute sync forecasts, "
                    "role enablement impact, role criteria analysis with fewer roles, and configuration "
                    "snapshots. Read-only: deleting is the separate iscr-clean command.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name, func, help_text, aliases=()):
        p = commands.add_parser(name, help=help_text, description=help_text, parents=[common],
                                aliases=list(aliases))
        p.set_defaults(func=func)
        return p

    def formats(p, choices=("xlsx", "pdf", "csv"), default=("xlsx", "pdf")):
        p.add_argument("--format", nargs="+", choices=list(choices), default=list(default),
                       help=f"output formats (default: {' '.join(default)})")

    def output(p, what="output path without extension"):
        p.add_argument("--output", "-o", help=f"{what} (default: in --output-dir, timestamped)")

    p = command("search", _search, "Report on a search index: one line per object, nested access "
                                   "consolidated, summary charts.")
    p.add_argument("type", nargs="?", help="identities, access-profiles, roles, entitlements, events, "
                                           "account-activities, workflows, or a search index")
    p.add_argument("--query", "-q", help="search query (default: '*')")
    p.add_argument("--columns", help="comma-separated fields instead of the default columns")
    p.add_argument("--group-by", help="comma-separated fields to count and chart")
    p.add_argument("--expand", help="also one line per nested item (see 'types')")
    p.add_argument("--definition", metavar="JSON", help="saved report definition (options override it)")
    p.add_argument("--limit", type=int, help="stop after this many results")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=2000, help="rows in the PDF table (default 2000)")
    formats(p)
    output(p)

    command("types", _types, "List the search report types.")

    p = command("applications", _applications,
                "Applications (the source apps of the Applications page and the Request Center) with the "
                "fields "
                "you choose: one line per application, or one per access profile with --expand "
                "access-profiles; --list-fields lists the fields. Changes nothing.",
                aliases=["apps"])
    p.add_argument("--columns",
                   help="comma-separated fields instead of the default columns (see --list-fields)")
    p.add_argument("--list-fields", action="store_true", help="list the fields that can be chosen, then stop")
    p.add_argument("--name", action="append", metavar="NAME",
                   help="only the applications with this name, * and ? as wildcards (repeatable)")
    p.add_argument("--filter", metavar="FILTER",
                   help='filter of the API, e.g. \'name sw "SAP"\' or "enabled eq true"')
    p.add_argument("--group-by", help="comma-separated fields to count and chart")
    p.add_argument("--expand", choices=["access-profiles"], help="also one line per access profile")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=2000, help="rows in the PDF table (default 2000)")
    formats(p)
    output(p)

    p = command("campaigns", _campaigns, "Certification campaign dashboard: progress, decisions, "
                                         "reviewers, overdue certifications.")
    p.add_argument("--campaign", action="append", metavar="NAME_OR_ID",
                   help="only this campaign (repeatable)")
    p.add_argument("--status", nargs="+", type=str.upper, metavar="STATUS",
                   help="only campaigns in these statuses, e.g. ACTIVE COMPLETED")
    p.add_argument("--since", metavar="YYYY-MM-DD", help="only campaigns created since this date")
    p.add_argument("--items", action="store_true", help="also every reviewed access item (slower)")
    p.add_argument("--no-summaries", action="store_true", help="skip approved/revoked counts (faster)")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p, ("xlsx", "pdf"))
    output(p)

    p = command("changes", _changes, "Identity attribute changes with old and new values over a period.")
    p.add_argument("--attributes", help="comma-separated attributes, e.g. department,manager (default: all)")
    p.add_argument("--exclude", help="comma-separated attributes to leave out")
    when = p.add_mutually_exclusive_group()
    when.add_argument("--days", type=int, default=30, help="the last N days (default 30)")
    when.add_argument("--since", metavar="YYYY-MM-DD", help="from this date to now")
    p.add_argument("--query", "-q", help="only identities matching this search query")
    p.add_argument("--max-identities", type=int, help="stop after reading this many identities")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p)
    output(p)

    p = command("sources", _sources, "Status and capabilities of the sources: health, cluster, how ISC "
                                     "provisions them (connector, service desk or manual), features, "
                                     "provisioning policies, correlation, attribute sync, aggregation "
                                     "schedule and last aggregation, accounts, with checks.")
    p.add_argument("--source", action="append", metavar="NAME",
                   help="only the sources with this name, * and ? as wildcards (repeatable)")
    p.add_argument("--quick", action="store_true",
                   help="read the source list only (one call): no policies, schedules, correlation, "
                        "attribute sync, last aggregation or account counts")
    p.add_argument("--stale-days", type=int, default=7, metavar="DAYS",
                   help="flag the sources not aggregated for more than DAYS days (default 7)")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p)
    output(p)

    p = command("onboarding", _onboarding,
                "For management: the applications onboarded over a period (their production connected; "
                "by default the last 12 months), per month, compared with the same period before, those "
                "in progress (test environments only) and the environments connected, and what ISC does "
                "for them: how it manages their accounts (automatically, by service desk tickets or by "
                "hand), what it does (account creation, enable / disable, passwords...), whether users "
                "can request them. The environment of a source is at the end of its name: 'Cegid - QAL' "
                "is the QAL environment of Cegid.",
                aliases=["kpi"])
    when = p.add_mutually_exclusive_group()
    when.add_argument("--months", type=int, metavar="N",
                      help="the last N months, the current one included (default 12)")
    when.add_argument("--since", metavar="YYYY-MM-DD",
                      help="from this date, compared with as many days before")
    p.add_argument("--until", metavar="YYYY-MM-DD", help="up to this date, included (default: today)")
    p.add_argument("--by", choices=["week", "month", "quarter", "year"], default="month",
                   help="count per week, month (default), quarter or year")
    p.add_argument("--no-access-profiles", action="store_true",
                   help="do not read the access profiles of the new applications (one call each)")
    p.add_argument("--mapping", metavar="CSV",
                   help="the application and environment of the sources not named '<application> - "
                        "<environment>': columns Name in ISC, Application, Environment (as in the "
                        "environments CSV)")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p)
    output(p)

    p = command("mappings", _mappings, "Identity attribute mappings of the identity profiles: how every "
                                       "identity attribute is built, as a tree of its transforms, where it "
                                       "is used, with checks.", aliases=["identity-profiles", "profiles"])
    p.add_argument("--from", dest="source", nargs="+", metavar="PATH",
                   help="exported JSON files or folders instead of the tenant")
    p.add_argument("--profile", action="append", metavar="NAME", help="only this profile (repeatable)")
    formats(p, ("xlsx", "pdf", "html"), default=("xlsx", "pdf", "html"))
    output(p)

    p = command("transforms", _transforms, "Transform analysis: what is broken, risky, repeated or more "
                                           "complex than needed, with optimized drafts that give the same "
                                           "result and an optimization plan for the whole tenant. Changes "
                                           "nothing.")
    p.add_argument("--from", dest="source", nargs="+", metavar="PATH",
                   help="exported JSON files or folders instead of the tenant")
    p.add_argument("--no-drafts", action="store_true", help="the report only, without the optimized drafts")
    p.add_argument("--title", help="report title")
    formats(p, ("xlsx", "pdf"))
    output(p, "output folder")

    p = command("migration", _migration, "Impact of replacing a source: identity profiles, mappings and "
                                         "transforms, and every object that depends on it (roles, access "
                                         "profiles, SoD policies, lifecycle states, provisioning policies, "
                                         "workflows, rules...), with what to do and draft JSON. Changes "
                                         "nothing.")
    p.add_argument("--old-source", required=True, metavar="NAME", help="the source to replace")
    p.add_argument("--new-source", metavar="NAME",
                   help="the source that replaces it; leave it out when it is not chosen yet: the impacts "
                        "are listed, without drafts")
    p.add_argument("--attribute-map", metavar="CSV", help="old_attribute;new_attribute (the "
                                                          "attribute-mapping.csv of a previous run)")
    p.add_argument("--from", dest="source", nargs="+", metavar="PATH",
                   help="exported JSON files or folders instead of the tenant")
    p.add_argument("--in-place", action="store_true", help="update impacted transforms instead of copying")
    p.add_argument("--suffix", help="name suffix of copied transforms and new profiles")
    p.add_argument("--no-pdf", action="store_true", help="Excel only")
    output(p, "output folder")

    p = command("analyze-before-sync", _sync, "Forecast the bulk updates ISC could send to the target if "
                                              "attribute synchronization is enabled on a source. "
                                              "Changes nothing.", aliases=["analyzebeforesync"])
    p.add_argument("source", metavar="SOURCE", help="source name")
    p.add_argument("--map", action="append", metavar="IDENTITY=ACCOUNT",
                   help="also compare this identity attribute with this account attribute (repeatable)")
    p.add_argument("--map-file", metavar="CSV", help="identity_attribute;account_attribute lines to compare "
                                                      "in addition")
    p.add_argument("--only-map", action="store_true", help="compare only --map/--map-file, ignore the "
                                                           "provisioning policy")
    p.add_argument("--exclude", action="append", metavar="ATTRIBUTE",
                   help="leave out attributes that will never be synchronised: account or identity "
                        "attribute names, comma-separated, * and ? as wildcards, or IDENTITY=ACCOUNT pairs "
                        "(repeatable)")
    p.add_argument("--exclude-file", metavar="FILE", help="attributes to leave out, one per line, as for "
                                                          "--exclude (# starts a comment)")
    p.add_argument("--usage", nargs="+", type=str.upper, choices=list(USAGE_CHOICES), default=["CREATE"],
                   help="provisioning policy usage type(s) to read (default: CREATE)")
    p.add_argument("--threshold", type=float, default=10.0, metavar="PERCENT",
                   help="share of accounts to update that is flagged as a bulk update (default 10)")
    p.add_argument("--max-details", type=int, default=100_000, help="rows in the Accounts and Changes "
                                                                    "sheets (the CSV has them all)")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p)
    output(p)

    p = command("leavers", _leavers, "Leavers who still have access: identities in a leaver lifecycle "
                                     "state with enabled accounts, and whether the state should have "
                                     "disabled them.")
    p.add_argument("--states", nargs="+", metavar="STATE",
                   help="leaver lifecycle states (technical names); default: the states configured as "
                        "inactive")
    p.add_argument("--exclude-source", action="append", metavar="NAME",
                   help="ignore this source (repeatable)")
    p.add_argument("--include-authoritative", action="store_true",
                   help="also list accounts of authoritative sources (left out by default)")
    p.add_argument("--date-attribute", metavar="ATTRIBUTE",
                   help="identity attribute holding the departure date (e.g. endDate), for the days "
                        "since leaving")
    p.add_argument("--grace", type=int, default=0, metavar="DAYS",
                   help="days allowed to revoke access after the departure date (with --date-attribute)")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p)
    output(p)

    p = command("externals", _externals, "Externals who left: accounts of non-employee and delimited file "
                                         "sources whose end date, and their identity's, is at least --days "
                                         "past, with what deleting them leaves behind (accounts left "
                                         "uncorrelated, owned objects, people managed), and a plan of those "
                                         "to delete with iscr-clean. Changes nothing.")
    p.add_argument("--source", action="append", required=True, metavar="NAME",
                   help="a non-employee, Non-Employee Risk Management or delimited file source (repeatable)")
    p.add_argument("--days", type=int, required=True,
                   help="only accounts whose end date is at least DAYS days past")
    p.add_argument("--account-attribute", metavar="ATTRIBUTE",
                   help="account attribute holding the end date (default: the end date of the non-employee "
                        "record, endDate on other sources)")
    p.add_argument("--identity-attribute", default="endDate", metavar="ATTRIBUTE",
                   help="identity attribute holding the end date, compared with the account's (default "
                        "endDate; '' not to compare)")
    p.add_argument("--date-format", metavar="FORMAT",
                   help="format of the end dates, e.g. %%d/%%m/%%Y (default: ISO 8601, yyyyMMdd, and "
                        "dd/MM/yyyy or MM/dd/yyyy when the values tell which)")
    p.add_argument("--states", nargs="+", metavar="STATE",
                   help="leaver lifecycle states (technical names); default: the states configured as "
                        "inactive")
    p.add_argument("--strict", action="store_true",
                   help="keep for review the accounts whose deletion leaves something behind: enabled "
                        "accounts on other sources (left uncorrelated), owned objects, people managed, a "
                        "lifecycle state that is not a leaver state (by default they are warnings)")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p)
    output(p)

    p = command("attribute", _attribute,
                "Detailed report on identity attributes: how each identity profile computes them, everything "
                "that uses them (transforms, provisioning policies, roles, segments, correlation, workflows) "
                "and the quality of their values. Changes nothing.", aliases=["attributes"])
    p.add_argument("attributes", nargs="+", metavar="ATTRIBUTE",
                   help="identity attributes, by technical or display name, e.g. department endDate")
    p.add_argument("--query", "-q", default="*",
                   help="only the identities matching this search query, for the values (default: all)")
    p.add_argument("--max-identities", type=int, help="stop reading identities after this many")
    p.add_argument("--top", type=int, default=25,
                   help="values listed per attribute in the Values sheet (default 25; the CSV has them all)")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p)
    output(p)

    p = command("attribute-values", _attribute_values,
                "The distinct values of identity attributes, or of combinations of them (jobCode+jobName), "
                "over every identity or those a search query selects: how many identities have each value, "
                "in which identity profiles, examples, the values to check (one value written in several "
                "ways, a code with several names), and CSV templates to give the new values "
                "(value-mapping.csv is the file role-analysis --value-map reads). Changes nothing.",
                aliases=["values"])
    p.add_argument("attributes", nargs="+", metavar="ATTRIBUTE",
                   help="identity attributes, by technical or display name; join several with + for the "
                        "combinations of their values, e.g. departmentDescription jobCode+jobName")
    p.add_argument("--query", "-q", default="*",
                   help="only the identities matching this search query, e.g. "
                        "'attributes.employeeType:\"Intern\"' (default: all)")
    p.add_argument("--max-identities", type=int, help="stop reading identities after this many")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p, ("xlsx", "pdf", "csv"), default=("xlsx", "csv"))
    output(p, "output folder")

    p = command("lifecycle", _lifecycle,
                "Documentation of the lifecycle states of each identity profile: a map of the states with "
                "the condition of each transition, how the cloudLifecycleState mapping gives them, what "
                "each state provisions, and what uses them (workflows, roles, segments, transforms, "
                "provisioning policies, connector rules), with checks, as a workbook, a PDF, a Word document "
                "and an interactive page. Changes nothing.",
                aliases=["lifecycle-states"])
    p.add_argument("--from", dest="source", nargs="+", metavar="PATH",
                   help="exported JSON files or folders (a snapshot) instead of the tenant")
    p.add_argument("--profile", action="append", metavar="NAME", help="only this profile (repeatable)")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p, ("xlsx", "pdf", "docx", "html"), default=("xlsx", "pdf", "docx", "html"))
    output(p)

    p = command("source-doc", _source_doc,
                "Documentation of the sources: what each one is and how it is connected, its account schema, "
                "the identity attributes it feeds, what ISC writes to it, correlation, lifecycle actions, "
                "access, and everything that depends on it, with a map of all the sources and the data flow "
                "of each one, as a workbook, a PDF, a Word document and an interactive page. Changes "
                "nothing.",
                aliases=["source-docs"])
    p.add_argument("--source", action="append", metavar="NAME",
                   help="only the sources with this name, * and ? as wildcards (repeatable; default: all)")
    p.add_argument("--from", dest="paths", nargs="+", metavar="PATH",
                   help="exported JSON files or folders (a snapshot) instead of the tenant")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p, ("xlsx", "pdf", "docx", "html"), default=("xlsx", "pdf", "docx", "html"))
    output(p)

    p = command("workflow-doc", _workflow_doc,
                "Documentation of the workflows: what starts each one, its steps in order as a flow map, "
                "what "
                "each step does with its inputs in words, the data it reads, what it changes or sends, the "
                "objects it names and whether they exist, its recent runs, with checks and a map of all the "
                "workflows, as a workbook, a PDF, a Word document and an interactive page. Secrets are never "
                "shown. Changes nothing.",
                aliases=["workflows"])
    p.add_argument("--workflow", action="append", metavar="NAME",
                   help="only the workflows with this name, * and ? as wildcards (repeatable; default: all)")
    p.add_argument("--from", dest="paths", nargs="+", metavar="PATH",
                   help="exported JSON files or folders (a snapshot) instead of the tenant")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p, ("xlsx", "pdf", "docx", "html"), default=("xlsx", "pdf", "docx", "html"))
    output(p)

    p = command("doc", _doc,
                "All the configuration in one interactive page, for the engineers: sources, identity "
                "attribute "
                "mappings and transforms, lifecycle states and roles, workflows, each in a tab; an overview "
                "with "
                "every point to check, one search across everything, and links from one area to the others. "
                "Works offline. Changes nothing.",
                aliases=["config-doc"])
    p.add_argument("--from", dest="paths", nargs="+", metavar="PATH",
                   help="exported JSON files or folders (a snapshot) instead of the tenant")
    p.add_argument("--only", nargs="+", choices=["sources", "mappings", "lifecycle", "workflows"],
                   help="only these areas (default: all)")
    p.add_argument("--title", help="page title")
    output(p)

    p = command("role-impact", _role_impact, "Impact of enabling a role: the identities its membership "
                                             "criteria select, the entitlements to provision and the "
                                             "accounts to create, who would lose it. Changes nothing.")
    p.add_argument("role", nargs="?", metavar="ROLE", help="role name")
    p.add_argument("--from", dest="source", action="append", metavar="PATH",
                   help="role JSON file or folder (an export, or a draft with new criteria) instead of the "
                        "tenant's definition, repeatable; identities are still read from the tenant")
    p.add_argument("--query", "-q", default="*", help="only identities matching this search query "
                                                      "(default: all)")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p)
    output(p)

    p = command("role-analysis", _role_analysis,
                "Analysis of the role criteria, for the migration of an HR source and to have fewer roles: "
                "each identity attribute and value the roles and dimensions select on, how many roles use "
                "each value and how many identities have it today, the values no identity has (an old value "
                "or format), value-mapping.csv for the HR team to give the new values, the criteria with the "
                "new values (--value-map, as JSON to apply), and the roles to merge or delete. Changes "
                "nothing.",
                aliases=["roles", "role-criteria"])
    p.add_argument("--old-source", metavar="NAME",
                   help="the source being replaced (the HR source): its identity attributes are flagged, and "
                        "only their values are left to define in value-mapping.csv")
    p.add_argument("--value-map", metavar="CSV",
                   help="value-mapping.csv of a previous run with the new values filled in: the criteria are "
                        "rewritten with them")
    p.add_argument("--query", "-q", default="*",
                   help="only the identities matching this search query, for the counts (default: all)")
    p.add_argument("--no-identities", action="store_true",
                   help="do not read the identities: the configuration only (faster, no counts)")
    p.add_argument("--from", dest="paths", nargs="+", metavar="PATH",
                   help="exported JSON files or folders (a snapshot) instead of the tenant; no identities")
    p.add_argument("--title", help="report title")
    p.add_argument("--pdf-max-rows", type=int, default=500, help="rows per PDF table (default 500)")
    formats(p)
    output(p, "output folder")

    from isc_reporter.snapshot import KINDS

    p = command("snapshot", _snapshot, "Configuration snapshot: every configuration object of the tenant as "
                                       "a JSON file, in a folder to keep under version control (git). "
                                       "Secrets are left out. Changes nothing.")
    p.add_argument("--only", nargs="+", choices=list(KINDS), metavar="TYPE",
                   help=f"only these types (default: all): {', '.join(KINDS)}")
    p.add_argument("--output", "-o", help="snapshot folder: a new or empty folder, or an earlier snapshot of "
                                          "the same tenant to bring up to date (default: in --output-dir, "
                                          "snapshot-<tenant>)")

    p = command("demo", _demo, "Write every report from fictional data, to see the output without a tenant.")
    output(p, "output folder")

    env_help = ("Tenant environments: create one per tenant and switch between them. The client secret is "
                "kept in the credential store of the computer (Windows Credential Manager, macOS "
                "Keychain...), never in a file.")
    p = commands.add_parser("env", help=env_help, description=env_help)
    p.set_defaults(func=_env)
    actions = p.add_subparsers(dest="action", required=True, metavar="ACTION")

    def action(name, help_text):
        return actions.add_parser(name, help=help_text, description=help_text, parents=[common])

    a = action("add", "Create or update an environment. The client secret is asked for and not shown.")
    a.add_argument("name", help="a short name, e.g. dev, sandbox, prod")
    a.add_argument("--url", required=True, help="tenant API base URL, e.g. https://acme.api.identitynow.com")
    a.add_argument("--client-id", required=True, help="client ID of the personal access token")
    a.add_argument("--secret-stdin", action="store_true",
                   help="read the client secret from standard input (scripts), instead of asking for it")
    a.add_argument("--use", action="store_true", help="also make it the current environment")
    a.add_argument("--no-check", action="store_true", help="save without checking that the tenant answers")
    action("list", "List the environments; * marks the current one.")
    a = action("use", "Make an environment the current one: commands run without --env use it.")
    a.add_argument("name")
    a = action("test", "Check that an environment connects (default: the current one).")
    a.add_argument("name", nargs="?")
    a = action("remove", "Remove an environment and its secret.")
    a.add_argument("name")
    a = action("import", "Move the credentials of a JSON file (config.json) into an environment.")
    a.add_argument("file", help="the JSON file, e.g. config.json")
    a.add_argument("--name", required=True, help="the environment to create")
    a.add_argument("--use", action="store_true", help="also make it the current environment")
    a.add_argument("--delete", action="store_true", help="delete the file once its credentials are saved")
    a.add_argument("--no-check", action="store_true", help="save without checking that the tenant answers")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.log_level, args.log_dir or None)
    # The SDK warns about every value of the tenant it does not know yet (new source features...).
    warnings.filterwarnings("ignore", message=".*must be one of", module=r"sailpoint\.")
    started = time.monotonic()
    try:
        return args.func(args)
    except UsageError as exc:
        log.error("%s", exc)
        return 2
    except KeyboardInterrupt:
        log.error("Interrupted")
        return 130
    finally:
        log.debug("Finished in %.1fs", time.monotonic() - started)


if __name__ == "__main__":
    sys.exit(main())
