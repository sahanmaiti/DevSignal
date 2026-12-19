# run_scraper.py
# Pilot roster only. Parked adapters stay importable and are not constructed.

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from processors.source_batch import load_source_fetches
from scrapers.roster import pilot_specs


def print_line(char="─", width=65):
    print(char * width)


def collect_pilot():
    print()
    print_line()
    print("  PILOT ROSTER")
    print_line()

    fetches = []
    for spec in pilot_specs():
        fetch = spec.adapter().collect()
        shown = len(fetch.jobs) if fetch.status == "ok" else 0
        detail = f" {fetch.error_code}" if fetch.error_code else ""
        print(
            f"  [{fetch.source}] {fetch.status}{detail} "
            f"requests={fetch.requests}/{fetch.limit_requests} "
            f"bytes={fetch.bytes_read}/{fetch.limit_bytes} jobs={shown}"
        )
        fetches.append(fetch)

    if fetches and all(fetch.status == "unavailable" for fetch in fetches):
        print("  Live fetch is disabled until source terms are approved. Gate 3 stays open.")
    return fetches


def main():
    from pipeline.legacy import refuse_legacy

    refuse_legacy("run_scraper.py")
    from notifications.telegram_bot import (
        send_digest,
        send_error_alert,
        send_run_summary,
    )
    from storage.db_client import db

    print()
    print_line("═")
    print("  DevSignal — Pilot discovery")
    print_line("═")

    run_id = db.start_scrape_run(triggered_by="manual")

    errors = ""
    kept_jobs = []
    source_counts = {}
    inserted = 0

    try:
        fetches = collect_pilot()
        report = load_source_fetches(db, fetches)
        kept_jobs = report.jobs
        for source in report.sources:
            source_counts[source.source] = len(source.jobs)
            print(
                f"  [{source.source}] load={source.status} "
                f"kept={len(source.jobs)} aliased={source.aliased} "
                f"inserted={len(source.inserted)} updated={len(source.updated)} "
                f"expired={source.expired}"
            )
        inserted = sum(len(source.inserted) for source in report.sources)
        problems = [
            f"{fetch.source}:{fetch.status}"
            for fetch in fetches
            if fetch.status not in ("ok", "empty", "unavailable")
        ]
        errors = ", ".join(problems)

        print()
        print_line("═")
        print("  Source breakdown:")
        print_line()
        for source, count in sorted(source_counts.items(), key=lambda item: item[1], reverse=True):
            bar = "█" * min(count, 30)
            print(f"  {source:<25} {bar} {count}")
        print_line()
        print(f"  {'TOTAL':<25} {len(kept_jobs)}")
        print_line("═")

        print()
        if inserted:
            print(f"[DB] Inserted {inserted} new jobs")
        else:
            print("[DB] No new jobs to insert")

        send_digest(kept_jobs)
        send_run_summary(
            jobs_found=sum(len(fetch.jobs) for fetch in fetches if fetch.status == "ok"),
            jobs_filtered=len(kept_jobs),
            jobs_new=len(kept_jobs),
            jobs_stored=inserted,
            sources=source_counts,
        )

        print()
        print_line("═")
        print(f"  RESULTS: {len(kept_jobs)} jobs from the roster")
        print_line("═")

        if kept_jobs:
            print()
            print(
                f"  {'#':<4} {'Company':<22} "
                f"{'Role':<24} {'Source':<15} {'Remote'}"
            )
            print(
                f"  {'─'*4} {'─'*22} "
                f"{'─'*24} {'─'*15} {'─'*8}"
            )
            for i, job in enumerate(kept_jobs[:20], 1):
                print(
                    f"  {i:<4} "
                    f"{job['company'][:20]:<22} "
                    f"{job['role'][:22]:<24} "
                    f"{job['job_source'][:13]:<15} "
                    f"{job['remote']}"
                )
            if len(kept_jobs) > 20:
                print(f"  ... and {len(kept_jobs) - 20} more")
            print()

        stats = db.get_stats()
        print_line()
        print(
            f"  DB totals: "
            f"{stats.get('total_jobs', 0)} stored · "
            f"{stats.get('unscored_count', 0)} unscored · "
            f"{stats.get('remote_count', 0)} remote"
        )
        print_line()

    except Exception as e:
        errors = str(e)
        print(f"\n[ERROR] {e}")
        send_error_alert(str(e))
        import traceback
        traceback.print_exc()
        raise

    finally:
        db.finish_scrape_run(
            run_id=run_id,
            jobs_found=len(kept_jobs),
            jobs_new=inserted,
            errors=errors,
        )

    return kept_jobs


if __name__ == "__main__":
    main()
