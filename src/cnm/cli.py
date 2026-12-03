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
