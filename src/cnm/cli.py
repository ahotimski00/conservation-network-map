"""Command line entry point: one command per source, plus build steps."""

from __future__ import annotations

import typer

from cnm import __version__
from cnm.config import ensure_dirs

app = typer.Typer(help="Conservation network map pipeline.", no_args_is_help=True)
fetch = typer.Typer(help="Download and cache one public source.", no_args_is_help=True)
app.add_typer(fetch, name="fetch")


@app.callback()
def _main() -> None:
    ensure_dirs()


@app.command()
def version() -> None:
    """Print the pipeline version."""
    typer.echo(__version__)


@fetch.command("bmf")
def fetch_bmf(refresh: bool = False) -> None:
    """IRS Exempt Organizations Business Master File (national)."""
    from cnm.sources import bmf

    df = bmf.fetch(refresh=refresh)
    typer.echo(f"BMF: {df.height:,} organizations")


@fetch.command("irs")
def fetch_irs() -> None:
    """IRS 990 e-file XML for target organizations (range reads, cached)."""
    from cnm.sources import irs_pipeline

    got = irs_pipeline.fetch()
    typer.echo(f"IRS: {got.height:,} filings cached")


@fetch.command("footprints")
def fetch_footprints(refresh: bool = False) -> None:
    """Maine Conserved Lands parcels and PAD-US 4.1 attributes for the region."""
    from cnm.sources import footprints

    mcl = footprints.fetch_mcl(refresh=refresh)
    pad = footprints.fetch_padus(refresh=refresh)
    typer.echo(f"Maine Conserved Lands: {len(mcl):,} parcels; PAD-US: {pad.height:,} records")


@fetch.command("usaspending")
def fetch_usaspending() -> None:
    """Federal grants, cooperative agreements and subawards for the region."""
    from cnm.sources import usaspending

    prime = usaspending.fetch_prime()
    sub = usaspending.fetch_sub()
    rec = usaspending.fetch_prime_recipients(sub)
    typer.echo(f"USAspending: {prime.height:,} prime awards, {sub.height:,} subawards, "
               f"{rec.height:,} subaward primes")


@fetch.command("directories")
def fetch_directories(refresh: bool = False) -> None:
    """Maine Land Trust Network listing and LTAC accreditation directory."""
    from cnm.config import settings
    from cnm.sources import directories

    m = directories.fetch_mltn(refresh=refresh)
    a = directories.fetch_ltac(settings().region.state, refresh=refresh)
    typer.echo(f"MLTN: {m.height} listed land trusts; LTAC: {a.height} in region")


@app.command()
def resolve() -> None:
    """Entity resolution over every source; writes mentions and the review file."""
    import polars as pl

    from cnm.er import pipeline

    df = pipeline.run()
    summary = df.group_by("source", "band").len().sort("source", "band")
    typer.echo(str(summary))
    typer.echo(f"uncertain matches for review: {pipeline.UNCERTAIN_PATH}")
    _ = pl


@app.command()
def evaluate() -> None:
    """Entity-resolution precision on the gold set and the hand-labeled set."""
    from cnm.er import evaluate as ev
    from cnm.er.pipeline import build_resolver

    m = ev.report(build_resolver().index)
    for key in ("with_address", "state_hint_only"):
        typer.echo(key)
        for r in m[key]:
            typer.echo(f"  >= {r['threshold']}: coverage {r['coverage']:.1%}, precision {r['precision']}")
    typer.echo(f"report: {ev.REPORT_PATH}")


@app.command()
def build() -> None:
    """Build the graph, compute metrics and write Parquet, GeoParquet and web JSON."""
    from cnm.graph import build as gb
    from cnm.graph import export

    stats = export.write(gb.build())
    typer.echo(stats)


@fetch.command("boundaries")
def fetch_boundaries(refresh: bool = False) -> None:
    """Census county boundaries for the region (offline map base)."""
    from cnm.sources import boundaries

    typer.echo(f"counties: {boundaries.fetch(refresh=refresh)}")


@app.command("sample-labels")
def sample_labels_cmd() -> None:
    """Draw a stratified sample of name-only matches into review/er_labels.csv for hand labeling."""
    from cnm.er import evaluate as ev

    df = ev.sample_labels()
    typer.echo(f"{df.height} rows in {ev.LABELS_PATH}")


@app.command("extract-partners")
def extract_partners(limit: int = typer.Option(None, help="Read at most this many pages")) -> None:
    """Stretch: extract named partners from public pages with Claude (needs ANTHROPIC_API_KEY)."""
    from cnm import extract

    df = extract.run(limit=limit)
    typer.echo(f"{df.height} extracted rows in {extract.OUT_PATH}; review them, then run `cnm build`")


@app.command("extract-report")
def extract_report() -> None:
    """Precision of text-extracted partners on the reviewed rows."""
    from cnm import extract

    typer.echo(extract.report())


@app.command("suggestions-import")
def suggestions_import(csv_path: str) -> None:
    """Import approved rows from the suggestion form's response sheet (CSV export)."""
    from pathlib import Path

    from cnm import suggestions

    df = suggestions.import_csv(Path(csv_path))
    typer.echo(f"{df.height} approved suggestions in {suggestions.APPROVED_PATH}")


def _run_all() -> None:
    from cnm import db
    from cnm.config import settings
    from cnm.er import evaluate as ev
    from cnm.er import pipeline
    from cnm.graph import build as gb
    from cnm.graph import export
    from cnm.sources import bmf, boundaries, directories, footprints, irs_pipeline, usaspending

    bmf.fetch()
    footprints.fetch_mcl()
    footprints.fetch_padus()
    sub = usaspending.fetch_sub()
    usaspending.fetch_prime()
    usaspending.fetch_prime_recipients(sub)
    directories.fetch_mltn()
    directories.fetch_ltac(settings().region.state)
    boundaries.fetch()
    irs_pipeline.fetch()
    irs_pipeline.parse_all()
    pipeline.run()  # finds in-region EINs linked from other sources
    irs_pipeline.fetch()  # ...and fetches their filings
    irs_pipeline.parse_all()
    pipeline.run()
    ev.report(pipeline.build_resolver().index)
    typer.echo(export.write(gb.build()))
    typer.echo(db.build())


@app.command()
def all() -> None:  # noqa: A001 - command name
    """Run every step: fetch all sources, parse, resolve (twice), evaluate, build, then the DuckDB store."""
    _run_all()


@app.command()
def rebuild() -> None:
    """Rebuild everything from the cached raw downloads only; any cache miss is an error, never a download."""
    import os
    import time

    from cnm.http import OFFLINE_ENV

    os.environ[OFFLINE_ENV] = "1"
    t0 = time.monotonic()
    _run_all()
    typer.echo(f"rebuilt offline in {time.monotonic() - t0:.0f} s")


@app.command("db")
def db_cmd() -> None:
    """Load the processed Parquet, parcels and metadata into data/processed/cnm.duckdb."""
    from cnm import db

    typer.echo(db.build())


@app.command("export-bq")
def export_bq() -> None:
    """Write the DuckDB tables as Parquet (geometry as WKT) for loading into the BigQuery sandbox; see sql/bigquery/."""
    from cnm import db

    counts = db.export_bq()
    typer.echo(f"{counts}\nfiles in {db.BQ_DIR}; load them with sql/bigquery/README.md")


@app.command("load-bq")
def load_bq(
    project: str = typer.Option(..., envvar="CNM_BQ_PROJECT", help="Google Cloud project id"),
    dataset: str = typer.Option("cnm", help="BigQuery dataset (created if missing; its tables are replaced)"),
    location: str = typer.Option("US", help="BigQuery location for the dataset and jobs"),
) -> None:
    """Export, load into BigQuery, build GEOGRAPHY tables and check every query against DuckDB (needs the bq extra)."""
    from cnm import bq

    checks = bq.run(project, dataset, location)
    for c in checks:
        typer.echo(f"{'PASS' if c.ok else 'FAIL'}  {c.name}: {c.detail}")
    failed = [c for c in checks if not c.ok]
    typer.echo(f"{len(checks) - len(failed)} of {len(checks)} checks passed.")
    if failed:
        raise typer.Exit(1)


@app.command("parse-irs")
def parse_irs() -> None:
    """Parse cached 990 XML into filings, grants and related-org tables."""
    from cnm.sources import irs_pipeline

    f, g, r = irs_pipeline.parse_all()
    typer.echo(f"parsed {f.height:,} filings, {g.height:,} grants, {r.height:,} related orgs")
