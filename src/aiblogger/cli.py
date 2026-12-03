"""Command line: `aiblogger --help` (or `python -m aiblogger --help`)."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

import typer
from dotenv import load_dotenv

from .config import Settings
from .memory.history import BlogHistory
from .workspace import Workspace, list_companies

load_dotenv()
# Libraries log at WARNING and above; our own modules at INFO (progress of each stage).
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
logging.getLogger("aiblogger").setLevel(logging.INFO)

app = typer.Typer(help="AI Blogger — research, plan and write SEO blog posts for any company.",
                  no_args_is_help=True)
history_app = typer.Typer(help="View and edit a company's blog history (memory).")
app.add_typer(history_app, name="history")


@app.command()
def companies() -> None:
    """List configured companies."""
    for slug in list_companies():
        typer.echo(slug)


@app.command()
def check(company: str) -> None:
    """Validate a company's configuration and show which LLM models it will use."""
    from .llm import LLM

    ws = Workspace.load(company)
    llm = LLM.for_workspace(ws)
    typer.echo(f"Company:   {ws.profile.name} ({ws.profile.slug})")
    typer.echo(f"Pack:      {ws.pack.name} (rules: {len(ws.pack.writing_rules)})")
    typer.echo(f"Sources:   {len(ws.sources.priority_sources)} priority, "
               f"{len(ws.sources.knowledge_documents)} knowledge docs")
    for role, model in llm.settings.roles.items():
        typer.echo(f"LLM {role:<9} {model}")
    integ = ws.profile.integrations
    typer.echo(f"GSC: {integ.search_console.enabled}  Ads: {integ.google_ads.enabled}  "
               f"Trends: {integ.google_trends.enabled}")


@app.command("init-company")
def init_company(slug: str, name: str = typer.Option(..., help="Company display name"),
                 pack: str = typer.Option("generic", help="Industry pack under packs/")) -> None:
    """Create a new company folder from the template."""
    settings = Settings.load()
    dest = settings.path("companies_dir") / slug
    if dest.exists():
        raise typer.BadParameter(f"{dest} already exists")
    template = settings.root / "templates" / "company"
    shutil.copytree(template, dest)
    profile = dest / "profile.yaml"
    profile.write_text(profile.read_text(encoding="utf-8")
                       .replace("__SLUG__", slug).replace("__NAME__", name).replace("__PACK__", pack),
                       encoding="utf-8")
    typer.echo(f"Created {dest}. Edit profile.yaml and sources.yaml, then run: aiblogger check {slug}")


@app.command()
def ingest(company: str) -> None:
    """Load the company's knowledge documents into its knowledge base."""
    from .knowledge.ingest import ingest as do_ingest

    n = do_ingest(Workspace.load(company))
    typer.echo(f"Stored {n} chunks.")


@app.command()
def onboard(slug: str,
            name: str = typer.Option(..., help="Company display name"),
            goals: str = typer.Option(..., help="The company's goals and agenda, in plain words"),
            docs: list[Path] = typer.Option([], "--doc", help="Company document (repeatable)"),
            website: str = typer.Option("", help="Company website"),
            check_urls: bool = typer.Option(True, help="Check suggested source URLs respond")) -> None:
    """Draft a new company profile from its documents and goals (review before running)."""
    from .llm import LLM
    from .onboarding.onboard import draft_company, write_company

    for d in docs:
        if not d.is_file():
            raise typer.BadParameter(f"Not a file: {d}")
    settings = Settings.load()
    llm = LLM(settings.llm)
    draft = draft_company(settings, llm, slug, name, goals, docs, website)
    dest = write_company(settings, slug, name, website, draft, docs, check_urls=check_urls)
    typer.echo(f"Draft created in {dest}. Review profile.yaml and sources.yaml, "
               f"then run: aiblogger check {slug}")


@app.command()
def run(company: str,
        stop_after: str = typer.Option(
            None, help="research | shortlist | demand | topic | write"),
        resume: Path = typer.Option(None, help="Existing run folder to continue"),
        force: bool = typer.Option(False, help="Export even if the post fails checks")) -> None:
    """Run the pipeline. Use --stop-after topic to review the topic brief before writing."""
    from .pipeline import Run, ValidationFailed

    try:
        out = Run(Workspace.load(company), run_dir=resume).run(stop_after=stop_after, force=force)
    except ValidationFailed as e:
        typer.echo("Post failed checks — not exported:", err=True)
        for err in e.errors:
            typer.echo(f"  - {err}", err=True)
        typer.echo(f"Fix {e.run_dir / '05_post.json'} and resume, or pass --force.", err=True)
        raise typer.Exit(1)
    typer.echo(f"Run folder: {out}")


@app.command()
def connect(company: str, service: str = typer.Argument(..., help="gsc"),
            client_secret: Path = typer.Option(..., help="OAuth client JSON (Desktop app) from Google Cloud")) -> None:
    """Connect a Google service read-only. Opens your browser to grant access."""
    from .demand import gsc
    from .demand.google_auth import connect as do_connect

    scopes = {"gsc": gsc.SCOPES}
    if service not in scopes:
        raise typer.BadParameter(f"Unknown service '{service}'; choose from {list(scopes)}")
    Workspace.load(company)  # validate the company exists
    do_connect(company, service, client_secret, scopes[service])
    typer.echo(f"Connected {service} for {company}. Token stored in the OS credential store.")


@app.command()
def disconnect(company: str, service: str = typer.Argument(..., help="gsc")) -> None:
    """Revoke and delete a stored Google token."""
    from .demand.google_auth import disconnect as do_disconnect

    if do_disconnect(company, service):
        typer.echo(f"Revoked and removed {service} token for {company}.")
    else:
        typer.echo("No stored token.")
    typer.echo("You can also review access at https://myaccount.google.com/permissions")


@app.command()
def kb(company: str, query: str, k: int = 5) -> None:
    """Search a company's knowledge base (to check ingest worked)."""
    from .knowledge.retrieve import search

    for c in search(Workspace.load(company), query, k):
        typer.echo(f"\n== {c.section} [{c.version}]\n{c.url}\n{c.text[:400]}")


@history_app.command("list")
def history_list(company: str) -> None:
    ws = Workspace.load(company)
    for p in BlogHistory(ws.data_dir / "history.db").all():
        typer.echo(f"{p.publish_date or '-':<10}  {p.primary_keyword:<30}  {p.title}")


@history_app.command("export")
def history_export(company: str, path: Path) -> None:
    ws = Workspace.load(company)
    n = BlogHistory(ws.data_dir / "history.db").export_csv(path)
    typer.echo(f"Exported {n} posts to {path}")


@history_app.command("import")
def history_import(company: str, path: Path) -> None:
    """Import/update posts from CSV (columns: title, publish_date, primary_keyword,
    tags (semicolon-separated), summary, slug, url, part_of). Rows match on slug."""
    ws = Workspace.load(company)
    n = BlogHistory(ws.data_dir / "history.db").import_csv(path)
    typer.echo(f"Imported {n} posts.")


if __name__ == "__main__":
    app()
