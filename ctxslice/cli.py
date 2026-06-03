"""
cli.py — ctxslice command-line interface.

Commands:
  ctxslice run     — main pipeline: chunk → index → score → render
  ctxslice index   — pre-build index for a repo (useful on first run)
  ctxslice stats   — show index stats for a repo
  ctxslice clear   — wipe the index for a repo
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from rich.table import Table
from rich import print as rprint

from ctxslice import __version__

app = typer.Typer(
    name="ctxslice",
    help="Semantic context pre-processor for Cursor. Prune your codebase before the LLM sees it.",
    add_completion=False,
)

@app.callback(invoke_without_command=True)
def main(version: bool = typer.Option(False, "--version", "-V", is_eager=True)):
    if version:
        typer.echo(f"ctxslice {__version__}")
        raise typer.Exit()
    
console = Console()


def _resolve_repo(repo: Optional[Path]) -> Path:
    root = repo or Path.cwd()
    if not root.exists():
        console.print(f"[red]Error:[/red] repo path does not exist: {root}")
        raise typer.Exit(1)
    return root.resolve()


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------

@app.command()
def run(
    task: str = typer.Argument(..., help="What you're trying to do. E.g. 'add pagination to UserList'"),
    file: Optional[Path] = typer.Option(None, "--file", "-f", help="Active file you're working in"),
    repo: Optional[Path] = typer.Option(None, "--repo", "-r", help="Repo root (default: cwd)"),
    tokens: int = typer.Option(40_000, "--tokens", "-t", min=1000, help="Token budget for output context (minimum 1000)"),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="Output file (default: .ctxslice.md in repo root)"),
    top_k: int = typer.Option(80, "--top-k", help="Number of candidate chunks to retrieve from index"),
    no_index_update: bool = typer.Option(False, "--no-index-update", help="Skip re-indexing changed files"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
):
    """
    Main pipeline: chunk → index → score → render.

    Produces a .ctxslice.md file with only the relevant parts of your
    codebase for the given task. Drag it into Cursor as @context.
    """
    from .chunker import Chunker
    from .index import ChunkIndex
    from .scorer import Scorer
    from .renderer import Renderer

    repo_root = _resolve_repo(repo)

    # Validate --file: must exist and be inside repo_root
    active_file = None
    if file:
        active_file = file.resolve()
        if not active_file.exists():
            console.print(f"[red]Error:[/red] --file does not exist: {active_file}")
            raise typer.Exit(1)
        try:
            active_file.relative_to(repo_root)
        except ValueError:
            console.print(
                f"[red]Error:[/red] --file is outside --repo root.\n"
                f"  file: {active_file}\n"
                f"  repo: {repo_root}\n"
                f"Tip: run ctxslice from inside the repo, or pass --repo explicitly."
            )
            raise typer.Exit(1)

    output_path = output or (repo_root / ".ctxslice.md")

    console.print(Panel.fit(
        f"[bold cyan]ctxslice[/bold cyan] · [dim]{repo_root}[/dim]",
        subtitle=f"[italic]{task}[/italic]",
    ))

    # ---- Step 1: Chunk repo ------------------------------------------------
    with Progress(SpinnerColumn(), TextColumn("{task.description}"), console=console) as p:
        t = p.add_task("Chunking codebase...", total=None)
        chunker = Chunker()
        all_chunks = chunker.chunk_repo(repo_root)
        p.update(t, description=f"Chunked → [bold]{len(all_chunks)}[/bold] semantic units")
        p.stop()

    total_files = len({c.file_path for c in all_chunks})
    console.print(f"  Files: [bold]{total_files}[/bold]  Chunks: [bold]{len(all_chunks)}[/bold]")

    # ---- Step 2: Index (incremental) ----------------------------------------
    index = ChunkIndex(repo_root)

    if not no_index_update:
        with Progress(SpinnerColumn(), TextColumn("{task.description}"), console=console) as p:
            t = p.add_task("Checking index...", total=None)
            stale = index.needs_reindex(all_chunks)
            if stale:
                p.update(t, description=f"Embedding [bold]{len(stale)}[/bold] new/changed chunks...")
                index.add_chunks(stale)
                p.update(t, description=f"Index updated · [bold]{index.count()}[/bold] total chunks")
            else:
                p.update(t, description=f"Index up to date · [bold]{index.count()}[/bold] chunks")
            p.stop()
    else:
        console.print(f"  Index: skipped (--no-index-update)")

    if index.count() == 0:
        console.print("[yellow]Warning:[/yellow] index is empty. Run [bold]ctxslice index[/bold] first.")
        raise typer.Exit(1)

    # ---- Step 3: Query -------------------------------------------------------
    with Progress(SpinnerColumn(), TextColumn("{task.description}"), console=console) as p:
        t = p.add_task(f"Querying index (top {top_k})...", total=None)
        candidates = index.query(task, n_results=top_k)
        p.stop()

    console.print(f"  Candidates retrieved: [bold]{len(candidates)}[/bold]")

    # ---- Step 4: Score -------------------------------------------------------
    scorer = Scorer(repo_root, active_file=active_file)
    scored = scorer.score(candidates)
    stats = scorer.stats(scored)

    if verbose:
        table = Table(title="Score Distribution", show_header=True)
        table.add_column("Tier")
        table.add_column("Count", justify="right")
        table.add_row("HIGH (≥0.60)", str(stats["high"]))
        table.add_row("MEDIUM (≥0.35)", str(stats["medium"]))
        table.add_row("DROPPED (<0.35)", str(stats["dropped"]))
        console.print(table)

    # ---- Step 5: Pack --------------------------------------------------------
    packed, dep_surface = scorer.pack(scored, tokens, active_file=active_file)

    used_tokens = sum(s.chunk.token_estimate for s in packed)
    dep_tokens = sum(c.token_estimate for c in dep_surface)
    total_out = used_tokens + dep_tokens
    high = sum(1 for s in packed if s.tier == "HIGH")
    medium = sum(1 for s in packed if s.tier == "MEDIUM")

    console.print(f"  Packed: [bold green]{len(packed)} chunks[/bold green] "
                  f"([cyan]{high} HIGH[/cyan] + [yellow]{medium} MEDIUM[/yellow]) "
                  f"+ [dim]{len(dep_surface)} dep-surface[/dim]")
    console.print(f"  Tokens: [bold]{total_out:,}[/bold] / {tokens:,} "
                  f"([dim]{total_out / max(tokens, 1) * 100:.0f}% of budget[/dim])")

    # ---- Step 6: Render -------------------------------------------------------
    renderer = Renderer()
    content = renderer.render(
        packed=packed,
        dep_surface=dep_surface,
        task=task,
        active_file=active_file,
        repo_root=repo_root,
        total_chunks_before=len(all_chunks),
        total_files_before=total_files,
        token_budget=tokens,
    )
    renderer.write(content, output_path)

    console.print(f"\n[bold green]✓[/bold green] Written to [bold]{output_path}[/bold]")
    console.print(f"[dim]Drag {output_path.name} into Cursor chat as @context[/dim]")


# ---------------------------------------------------------------------------
# index
# ---------------------------------------------------------------------------

@app.command()
def index(
    repo: Optional[Path] = typer.Option(None, "--repo", "-r", help="Repo root (default: cwd)"),
    force: bool = typer.Option(False, "--force", help="Force full re-index (ignore hashes)"),
):
    """Pre-build the vector index for a repository."""
    from .chunker import Chunker
    from .index import ChunkIndex

    repo_root = _resolve_repo(repo)
    console.print(f"Indexing [bold]{repo_root}[/bold]...")

    chunker = Chunker()
    with Progress(SpinnerColumn(), TextColumn("{task.description}"), console=console) as p:
        t = p.add_task("Chunking...", total=None)
        all_chunks = chunker.chunk_repo(repo_root)
        p.update(t, description=f"Found [bold]{len(all_chunks)}[/bold] chunks")
        p.stop()

    idx = ChunkIndex(repo_root)

    if force:
        # Wipe and rebuild — guarantees no stale entries for deleted files survive
        idx.clear_all()
        to_index = all_chunks
    else:
        # Incremental — purges deleted files, re-embeds changed ones
        to_index = idx.needs_reindex(all_chunks)

    if not to_index:
        console.print("[green]Index already up to date.[/green]")
        return

    console.print(f"Embedding [bold]{len(to_index)}[/bold] chunks (this may take a minute on first run)...")

    with Progress(
        SpinnerColumn(),
        TextColumn("{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console,
    ) as p:
        t = p.add_task("Indexing...", total=len(to_index))
        # Process in batches for progress visibility
        batch = 50
        for i in range(0, len(to_index), batch):
            idx.add_chunks(to_index[i : i + batch], show_progress=False)
            p.advance(t, min(batch, len(to_index) - i))

    console.print(f"[bold green]✓[/bold green] Index ready · {idx.count()} chunks")


# ---------------------------------------------------------------------------
# stats
# ---------------------------------------------------------------------------

@app.command()
def stats(
    repo: Optional[Path] = typer.Option(None, "--repo", "-r"),
):
    """Show index stats for the current repository."""
    from .index import ChunkIndex

    repo_root = _resolve_repo(repo)
    idx = ChunkIndex(repo_root)
    count = idx.count()
    index_dir = repo_root / ".ctxslice" / "index"

    table = Table(title="ctxslice index stats", show_header=False)
    table.add_column("Key", style="bold")
    table.add_column("Value")
    table.add_row("Repo", str(repo_root))
    table.add_row("Index dir", str(index_dir))
    table.add_row("Chunks indexed", str(count))
    table.add_row("Status", "[green]ready[/green]" if count > 0 else "[yellow]empty[/yellow]")
    console.print(table)


# ---------------------------------------------------------------------------
# clear
# ---------------------------------------------------------------------------

@app.command()
def clear(
    repo: Optional[Path] = typer.Option(None, "--repo", "-r"),
    confirm: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Wipe the index for the current repository."""
    import shutil

    repo_root = _resolve_repo(repo)
    index_dir = repo_root / ".ctxslice"

    if not index_dir.exists():
        console.print("No index found.")
        return

    if not confirm:
        typer.confirm(f"Delete {index_dir}?", abort=True)

    shutil.rmtree(index_dir)
    console.print(f"[green]Cleared[/green] {index_dir}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    app()


if __name__ == "__main__":
    main()
