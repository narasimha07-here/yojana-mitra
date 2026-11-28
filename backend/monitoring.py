import argparse
import asyncio
import hashlib
import json
import logging
from datetime import datetime, timezone
from difflib import unified_diff

import httpx
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, Table, Text, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from .config import database_url
from .database import initialize_catalogue, metadata, open_database, schemes

SOURCES = {
    "pmuy": "https://www.myscheme.gov.in/schemes/pmuy",
    "pmjjby": "https://www.myscheme.gov.in/schemes/pmjjby",
    "pmsby": "https://www.myscheme.gov.in/schemes/pmsby",
    "farmer-insurance": "https://www.myscheme.gov.in/schemes/farmer-insurance",
    "daaa": "https://www.myscheme.gov.in/schemes/daaa",
}
SECTIONS = ("eligibilityCriteria", "schemeContent", "applicationProcess")
DETAILS_URL = "https://www.myscheme.gov.in/api/apisetu/schemes"
MAX_RESPONSE_BYTES = 1_000_000
logger = logging.getLogger(__name__)

source_state = Table(
    "source_state",
    metadata,
    Column("slug", ForeignKey(schemes.c.slug), primary_key=True),
    Column("checked_at", DateTime(timezone=True), nullable=False),
    Column("error", String(60)),
    Column("digest", String(64)),
    Column("content", JSON),
)

source_changes = Table(
    "source_changes",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("slug", ForeignKey(schemes.c.slug), nullable=False),
    Column("detected_at", DateTime(timezone=True), nullable=False),
    Column("previous_content", JSON, nullable=False),
    Column("new_content", JSON, nullable=False),
    Column("status", String(16), nullable=False, default="pending"),
    Column("reviewed_at", DateTime(timezone=True)),
    Column("review_note", Text),
)


def fetch_source(client: httpx.Client, slug: str) -> dict:
    with client.stream("GET", DETAILS_URL, params={"slug": slug, "lang": "en"}) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > MAX_RESPONSE_BYTES:
                raise ValueError("Response too large")

    payload = json.loads(data)
    record = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(record, dict) or record.get("slug") != slug:
        raise ValueError("Unrecognized scheme")
    english = record.get("en")
    if not isinstance(english, dict) or not all(isinstance(english.get(key), (dict, list)) for key in SECTIONS):
        raise ValueError("Unrecognized scheme content")
    return {key: english[key] for key in SECTIONS}


def fingerprint(content: dict) -> str:
    value = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def save_observation(
    engine: Engine, slug: str, content: dict | None, error: str | None,
    checked_at: datetime | None = None,
) -> None:
    checked_at = checked_at or datetime.now(timezone.utc)
    with engine.begin() as db:
        if engine.dialect.name == "sqlite":
            db.exec_driver_sql("BEGIN IMMEDIATE")
        scheme = db.execute(
            select(schemes.c.slug).where(schemes.c.slug == slug).with_for_update()
        ).scalar_one_or_none()
        if scheme is None:
            return

        statement = select(source_state).where(source_state.c.slug == slug)
        current = db.execute(statement).mappings().one_or_none()
        if current is not None:
            previous_check = current["checked_at"]
            if previous_check.tzinfo is None:
                previous_check = previous_check.replace(tzinfo=timezone.utc)
            if previous_check > checked_at:
                return

        values = {"checked_at": checked_at, "error": error}
        if content is not None:
            digest = fingerprint(content)
            if current and current["digest"] and current["digest"] != digest:
                db.execute(source_changes.insert().values(
                    slug=slug,
                    detected_at=checked_at,
                    previous_content=current["content"],
                    new_content=content,
                ))
            values.update(digest=digest, content=content)

        if current is None:
            db.execute(source_state.insert().values(slug=slug, **values))
        else:
            db.execute(update(source_state).where(source_state.c.slug == slug).values(**values))


def check_sources(engine: Engine) -> dict[str, str]:
    outcomes = {}
    with httpx.Client(timeout=12, headers={"Accept": "application/json"}) as client:
        for slug in SOURCES:
            checked_at = datetime.now(timezone.utc)
            try:
                content = fetch_source(client, slug)
            except httpx.HTTPStatusError as error:
                status = f"HTTP {error.response.status_code}"
                save_observation(engine, slug, None, status, checked_at)
                outcomes[slug] = status
            except (httpx.RequestError, ValueError) as error:
                status = type(error).__name__
                save_observation(engine, slug, None, status, checked_at)
                outcomes[slug] = status
            else:
                save_observation(engine, slug, content, None, checked_at)
                outcomes[slug] = "checked"
    return outcomes


async def monitor_daily(engine: Engine) -> None:
    while True:
        check = asyncio.create_task(asyncio.to_thread(check_sources, engine))
        try:
            outcomes = await asyncio.shield(check)
            logger.info("Official source checks: %s", outcomes)
        except asyncio.CancelledError:
            try:
                await check
            except SQLAlchemyError:
                logger.error("Official source checks could not be saved.")
            raise
        except SQLAlchemyError:
            logger.error("Official source checks could not be saved.")
        await asyncio.sleep(24 * 60 * 60)


def status_rows(engine: Engine) -> list[dict]:
    statement = select(source_state.c.slug, source_state.c.checked_at, source_state.c.error)
    with engine.connect() as db:
        return [dict(row) for row in db.execute(statement.order_by(source_state.c.slug)).mappings()]


def recent_changes(engine: Engine, status: str | None = None) -> list[dict]:
    statement = select(
        source_changes.c.id, source_changes.c.slug, source_changes.c.detected_at,
        source_changes.c.status, source_changes.c.reviewed_at, source_changes.c.review_note,
    ).order_by(source_changes.c.id.desc()).limit(50)
    if status is not None:
        statement = statement.where(source_changes.c.status == status)
    with engine.connect() as db:
        return [dict(row) for row in db.execute(statement).mappings()]


def change_diff(engine: Engine, change_id: int) -> str:
    statement = select(source_changes).where(source_changes.c.id == change_id)
    with engine.connect() as db:
        change = db.execute(statement).mappings().one_or_none()
    if change is None:
        raise ValueError("Change ID does not exist.")

    previous = json.dumps(change["previous_content"], ensure_ascii=False, sort_keys=True, indent=2)
    current = json.dumps(change["new_content"], ensure_ascii=False, sort_keys=True, indent=2)
    return "\n".join(unified_diff(
        previous.splitlines(), current.splitlines(), fromfile="Previous source", tofile="Current source",
        lineterm="",
    ))


def review_change(engine: Engine, change_id: int, decision: str, note: str) -> None:
    if decision not in {"confirmed", "dismissed"} or not note.strip():
        raise ValueError("Review requires a decision and a note.")
    statement = update(source_changes).where(
        source_changes.c.id == change_id, source_changes.c.status == "pending",
    ).values(status=decision, review_note=note.strip(), reviewed_at=datetime.now(timezone.utc))
    with engine.begin() as db:
        result = db.execute(statement)
        if not result.rowcount:
            raise ValueError("Change ID is absent or has already been reviewed.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Monitor and review official Yojana Mitra sources.")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "status", "pending"):
        commands.add_parser(command)
    show = commands.add_parser("show")
    show.add_argument("change_id", type=int)
    review = commands.add_parser("review")
    review.add_argument("change_id", type=int)
    review.add_argument("decision", choices=["confirmed", "dismissed"])
    review.add_argument("note")
    args = parser.parse_args()

    engine = open_database(database_url())
    try:
        initialize_catalogue(engine)
        if args.command == "run":
            report = check_sources(engine)
        elif args.command == "status":
            report = status_rows(engine)
        elif args.command == "pending":
            report = recent_changes(engine, "pending")
        elif args.command == "show":
            print(change_diff(engine, args.change_id))
            return
        else:
            review_change(engine, args.change_id, args.decision, args.note)
            print(f"Change {args.change_id} recorded as {args.decision}.")
            return
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    except ValueError as error:
        parser.exit(1, str(error) + "\n")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
