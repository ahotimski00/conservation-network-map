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


@app.command("parse-irs")
def parse_irs() -> None:
    """Parse cached 990 XML into filings, grants and related-org tables."""
    from cnm.sources import irs_pipeline

    f, g, r = irs_pipeline.parse_all()
    typer.echo(f"parsed {f.height:,} filings, {g.height:,} grants, {r.height:,} related orgs")
