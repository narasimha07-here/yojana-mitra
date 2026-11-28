"""Stage myScheme JSONL records and publish reviewed catalogue entries."""
import argparse
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import JSON, Column, DateTime, String, Table, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from .config import ROOT, database_url
from .database import initialize_catalogue, metadata, open_database, schemes

SLUG = r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}$"
BASE = "https://www.myscheme.gov.in/schemes/"
MAX_LINE_BYTES = 3_000_000

imports = Table(
    "scheme_import_review",
    metadata,
    Column("slug", String(80), primary_key=True),
    Column("language", String(8), primary_key=True),
    Column("status", String(12), nullable=False),
    Column("digest", String(64), nullable=False),
    Column("staged_at", DateTime(timezone=True), nullable=False),
    Column("published_at", DateTime(timezone=True)),
    Column("record", JSON, nullable=False),
)


class SourceRecord(BaseModel):
    slug: str = Field(pattern=SLUG)
    language: Literal["en", "hi"]
    source_url: str
    fetched_at: datetime
    search_fields: dict
    official_detail: dict | None

    @model_validator(mode="after")
    def validate_details(self):
        if self.official_detail is None:
            title = self.search_fields.get("schemeName")
            if self.search_fields.get("slug") != self.slug or not isinstance(title, str) or not title.strip():
                raise ValueError("the index entry is missing its scheme name or slug")
            return self
        details = self.official_detail.get("basicDetails")
        if not isinstance(details, dict) or not isinstance(details.get("schemeName"), str):
            raise ValueError("official_detail is missing the scheme name")
        return self


    def as_record(self) -> dict:
        # Source rich text can exceed Pydantic's serialization depth. Keep its
        # already validated JSON trees and serialize only the metadata here.
        record = self.model_dump(mode="json", exclude={"official_detail", "search_fields"})
        return {**record, "official_detail": self.official_detail, "search_fields": self.search_fields}


class ReviewedScheme(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    slug: str = Field(pattern=SLUG)
    title: str = Field(min_length=1, max_length=1000)
    short_name: str = Field(min_length=1, max_length=100)
    category: str = Field(min_length=1, max_length=100)
    level: Literal["Central", "State"]
    coverage: str = Field(min_length=1, max_length=160)
    summary: str = Field(min_length=1, max_length=3000)
    benefit: str = Field(default="", max_length=250)
    official_url: str
    application_url: str | None = None
    form_url: str | None = None
    status_url: str | None = None
    application_steps: str = ""
    eligibility_text: str = ""
    benefits_text: str = ""
    exclusions_text: str = ""
    questions: dict[str, str] = Field(default_factory=dict, max_length=32)
    documents: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list, max_length=40)
    # Structured facts used by the call flow to filter schemes without a language model.
    age_min: int | None = Field(default=None, ge=0, le=120)
    age_max: int | None = Field(default=None, ge=0, le=120)
    states: list[str] = Field(default_factory=list, max_length=40)
    individual: bool = True  # False for schemes aimed at businesses, institutions or infrastructure
    priority: int = Field(default=0, ge=0, le=1000)

    @field_validator("official_url", "application_url", "form_url", "status_url")
    @classmethod
    def https_link(cls, value):
        if value is None:
            return value
        url = urlsplit(value)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("links must use HTTPS without embedded credentials")
        return value

    @field_validator("questions")
    @classmethod
    def validate_questions(cls, value):
        for key, question in value.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key) or not 1 <= len(question.strip()) <= 350:
                raise ValueError("Each question needs a valid key and a nonempty prompt of at most 350 characters.")
        return value


class ReviewFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    language: Literal["en", "hi"]
    scheme: ReviewedScheme


def insert_for(engine, table):
    return (postgres_insert if engine.dialect.name == "postgresql" else sqlite_insert)(table)


def stamp():
    return datetime.now(timezone.utc)


def compact(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def read_source_records(source: Path):
    with source.open("rb") as file:
        line_no = 0
        while line := file.readline(MAX_LINE_BYTES + 1):
            line_no += 1
            if not line.strip():
                continue
            if len(line) > MAX_LINE_BYTES:
                raise ValueError(f"Line {line_no} exceeds the per-record size limit.")
            try:
                raw = SourceRecord.model_validate_json(line)
                if raw.source_url != BASE + raw.slug:
                    raise ValueError("source URL does not match the myScheme slug")
            except ValueError as error:
                raise ValueError(f"Line {line_no}: {error}") from None
            yield raw


def load(engine: Engine, source: Path) -> tuple[int, int]:
    staged = unchanged = 0
    with engine.begin() as db:
        for raw in read_source_records(source):
            revision = raw.official_detail if raw.official_detail is not None else raw.search_fields
            checksum = hashlib.sha256(compact(revision).encode("utf-8")).hexdigest()
            statement = insert_for(engine, imports).values(
                slug=raw.slug, language=raw.language, status="pending",
                digest=checksum, staged_at=stamp(), record=raw.as_record(),
            )
            saved = db.execute(statement.on_conflict_do_update(
                index_elements=[imports.c.slug, imports.c.language],
                set_={
                    "digest": checksum, "status": "pending", "record": statement.excluded.record,
                    "staged_at": statement.excluded.staged_at, "published_at": None,
                },
                where=imports.c.digest != checksum,
            ).returning(imports.c.slug)).scalar_one_or_none()
            if saved is not None:
                staged += 1
            else:
                unchanged += 1
    return staged, unchanged


def select_import(slug, language):
    return select(imports).where(imports.c.slug == slug, imports.c.language == language)


def source_row(engine, slug, language):
    with engine.connect() as db:
        row = db.execute(select_import(slug, language)).mappings().one_or_none()
    if row is None:
        raise ValueError(f"{slug} ({language}) is not in the review table.")
    return dict(row)


def scheme_template(record):
    source = record["official_detail"] or {}
    details = source.get("basicDetails") or {}
    fields = record["search_fields"]
    central = str((details.get("level") or {}).get("value") or fields.get("level", "")).casefold() == "central"
    categories = details.get("schemeCategory") or []
    category = next((item.get("label") for item in categories if isinstance(item, dict) and item.get("label")), "")
    category = category or next((value for value in fields.get("schemeCategory") or [] if isinstance(value, str) and value.strip()), "")
    states = [value for value in fields.get("beneficiaryState") or [] if isinstance(value, str) and value != "All"]
    coverage = (details.get("state") or {}).get("label") or ", ".join(states)
    summary = (source.get("schemeContent") or {}).get("briefDescription") or fields.get("briefDescription")
    return {
        "slug": record["slug"], "title": details.get("schemeName") or fields["schemeName"],
        "short_name": details.get("schemeShortTitle") or fields.get("schemeShortTitle") or record["slug"],
        "category": category,
        "level": "Central" if central else "State",
        "coverage": "India" if central else coverage,
        "summary": summary,
        "benefit": "", "official_url": record["source_url"],
        "application_url": None, "form_url": None, "status_url": None,
        "application_steps": "", "questions": {},
        "documents": official_documents(source), "tags": details.get("tags") or fields.get("tags") or [],
    }


def make_template(row):
    return {
        "source_digest": row["digest"], "language": row["language"],
        "scheme": scheme_template(row["record"]),
    }


def source_text(content) -> str:
    if isinstance(content, str):
        return " ".join(content.split())
    if isinstance(content, list):
        return " ".join(filter(None, (source_text(entry) for entry in content)))
    if isinstance(content, dict):
        return source_text(content.get("text") or content.get("children"))
    return ""


DOCUMENT_BLOCKS = {
    "paragraph", "list_item", "ol_list", "ul_list", "block_quote", "blockquote",
    "table", "table_row", "table_cell", "table_header",
}
DOCUMENT_LIST_MARKER = re.compile(r"^(?:#{1,6}\s+|>\s*|[-*+]\s+|\d+[.)]\s+)")


def is_document_block(node):
    kind = node.get("type")
    return isinstance(kind, str) and (
        kind in DOCUMENT_BLOCKS or kind.startswith(("heading_", "align_"))
    )


def document_blocks(content):
    """Read text in display order while preserving rich-text block boundaries."""
    nodes = content if isinstance(content, list) else [content]
    inline = []
    for node in nodes:
        if isinstance(node, str):
            inline.append(node)
        elif isinstance(node, dict):
            is_block = is_document_block(node)
            if is_block and inline:
                yield "".join(inline)
                inline.clear()
            text = node.get("text")
            parts = [text] if isinstance(text, str) else document_blocks(node.get("children"))
            if is_block:
                yield from parts
            else:
                inline.extend(parts)
    if inline:
        yield "".join(inline)


def official_documents(detail):
    section = detail.get("required_documents") or {}
    entries = [" ".join(unescape(text).split()) for text in document_blocks(section.get("documents_required"))]
    entries = list(filter(None, entries))
    if entries:
        return entries

    # The public response can also contain the source Markdown.
    markdown = section.get("documentsRequired_md")
    if not isinstance(markdown, str):
        return []
    for line in unescape(markdown).splitlines():
        text = DOCUMENT_LIST_MARKER.sub("", line.strip())
        text = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", text)
        text = re.sub(r"</?[a-zA-Z][^>]*>", "", text).replace("**", "").replace("__", "")
        if text := " ".join(text.split()):
            entries.append(text)
    return entries


def age_window(search_fields: dict) -> tuple[int | None, int | None]:
    """Widest age range across the source's categories; 0 and 100 mean "no limit"."""
    spans = [value for value in (search_fields.get("age") or {}).values() if isinstance(value, dict)]
    lows = [v["gte"] for v in spans if isinstance(v.get("gte"), int)]
    highs = [v["lte"] for v in spans if isinstance(v.get("lte"), int)]
    if not lows or not highs:
        return None, None
    low, high = min(lows), max(highs)
    return (low if low > 0 else None), (high if high < 100 else None)


def is_for_individuals(search_fields: dict, basic: dict) -> bool:
    labels = {
        (item.get("label") if isinstance(item, dict) else item)
        for item in (basic.get("targetBeneficiaries") or [])
    }
    return bool(labels & {"Individual", "Family", "All"}) or search_fields.get("schemeFor") in {"Individual", "Family"}


def bulk_scheme(row) -> ReviewedScheme:
    record = row["record"]
    template = scheme_template(record)
    detail = record["official_detail"] or {}
    criteria = detail.get("eligibilityCriteria") or {}
    content = detail.get("schemeContent") or {}
    procedures = detail.get("applicationProcess") or []
    steps = [
        source_text(procedure.get("process"))
        for procedure in procedures if isinstance(procedure, dict)
    ]
    found = record.get("search_fields") or {}
    low, high = age_window(found)
    template.update(
        age_min=low, age_max=high,
        states=[name for name in found.get("beneficiaryState", []) if isinstance(name, str) and name != "All"][:40],
        individual=is_for_individuals(found, detail.get("basicDetails") or {}),
        priority=found["priority"] if isinstance(found.get("priority"), int) and 0 <= found["priority"] <= 1000 else 0,
        eligibility_text=source_text(criteria.get("eligibilityDescription")),
        benefits_text=source_text(content.get("benefits")),
        exclusions_text=source_text(content.get("exclusions")),
        application_steps=" ".join(filter(None, steps)),
    )
    for procedure in procedures:
        if not isinstance(procedure, dict):
            continue
        url = procedure.get("url")
        if not isinstance(url, str) or any(character.isspace() for character in url):
            continue
        if procedure.get("mode", "").casefold() != "online":
            continue
        try:
            template["application_url"] = ReviewedScheme.https_link(url)
        except ValueError:
            continue
        break
    return ReviewedScheme.model_validate(template)


def export_catalogue(source: Path, destination: Path) -> tuple[int, int, int, int]:
    records = json.loads(destination.read_text(encoding="utf-8")) if destination.exists() else []
    if not isinstance(records, list) or any(
        not isinstance(record, dict) or not isinstance(record.get("slug"), str)
        for record in records
    ):
        raise ValueError(f"{destination} must contain a JSON array of scheme objects with slugs.")
    existing = {record["slug"]: record for record in records}
    if len(existing) != len(records):
        raise ValueError(f"{destination} contains duplicate slugs.")

    sources = {(raw.slug, raw.language): raw for raw in read_source_records(source)}
    matching = len(existing.keys() & {slug for slug, _ in sources})
    backfilled = 0
    added = {}
    errors = {}
    # English sorts before Hindi, matching the preference in read_batch.
    for (slug, language), raw in sorted(sources.items()):
        if slug in existing:
            record = existing[slug]
            if not record.get("documents") and (documents := official_documents(raw.official_detail or {})):
                record["documents"] = documents
                backfilled += 1
            continue
        if slug in added:
            continue
        try:
            scheme = bulk_scheme({"record": raw.as_record()})
        except (ValueError, TypeError, AttributeError, KeyError) as error:
            errors.setdefault(slug, f"{slug} ({language}): {error}")
            continue
        added[slug] = scheme.model_dump(exclude_none=True)
        errors.pop(slug, None)
    if errors:
        raise ValueError(f"Could not convert {len(errors)} schemes. First error: {next(iter(errors.values()))}")
    if not added and not backfilled and destination.exists():
        return 0, 0, matching, len(records)

    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=destination.parent, delete=False,
        ) as output:
            temp_path = Path(output.name)
            json.dump([*records, *added.values()], output, ensure_ascii=False, indent=2)
            output.write("\n")
        temp_path.replace(destination)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    return len(added), backfilled, matching - backfilled, len(records) + len(added)


def status_counts(db) -> dict:
    """How many staged records exist per status, and how many slugs are live in the catalogue."""
    rows = db.execute(select(imports.c.status, imports.c.slug)).all()
    totals: dict = {"staged_total": len(rows)}
    for status, _ in rows:
        totals[status] = totals.get(status, 0) + 1
    totals["live_catalogue"] = len(db.execute(select(schemes.c.slug)).all())
    return totals


def report(engine: Engine, source: Path) -> dict:
    """Explain why the review count differs from the number of records in the JSONL file."""
    in_file = []
    if source.is_file():
        with source.open(encoding="utf-8") as stream:
            in_file = [json.loads(line)["slug"] for line in stream if line.strip()]
    with engine.connect() as db:
        preview, _ = read_batch(db)
        staged = set(db.execute(select(imports.c.slug)).scalars().all())
        live = set(db.execute(select(schemes.c.slug)).scalars().all())
    return {
        "file": str(source), "records_in_file": len(in_file), "unique_slugs_in_file": len(set(in_file)),
        "in_file_but_not_staged": sorted(set(in_file) - staged)[:50],
        "in_file_but_not_staged_count": len(set(in_file) - staged),
        "totals": preview["totals"], "publishable_now": preview["count"],
        "already_live_count": len(preview["already_live"]), "blocked_count": len(preview["blocked"]),
        "blocked": preview["blocked"][:50],
        "staged_not_in_file_count": len(staged - set(in_file)),
        "live_slugs": len(live),
    }


def read_batch(db):
    # Publish one record per slug. The English source is canonical if both languages exist.
    live = select(schemes.c.slug)
    query = select(imports).where(
        imports.c.status == "pending",
        imports.c.slug.not_in(live),
    ).order_by(imports.c.slug, imports.c.language)
    candidates = []
    blocked = []
    accepted = set()
    for row in db.execute(query).mappings():
        slug = row["slug"]
        if slug in accepted:
            continue
        try:
            scheme = bulk_scheme(row)
        except (ValueError, TypeError, AttributeError, KeyError) as error:
            reason = str(error).strip().splitlines()[:3]
            blocked.append({"slug": slug, "language": row["language"],
                            "reason": f"{type(error).__name__}: " + " | ".join(reason)[:300]})
            continue
        accepted.add(slug)
        candidates.append((row["language"], row["digest"], scheme))
    skipped = db.execute(select(imports.c.slug).where(
        imports.c.status == "pending", imports.c.slug.in_(live),
    ).distinct()).scalars().all()
    snapshot = [
        (language, digest, scheme.model_dump())
        for language, digest, scheme in candidates
    ]
    batch_id = hashlib.sha256(compact(snapshot).encode("utf-8")).hexdigest()
    return {
        "batch": batch_id,
        "count": len(candidates),
        "schemes": [
            {"slug": scheme.slug, "title": scheme.title, "official_url": scheme.official_url}
            for _, _, scheme in candidates
        ],
        "already_live": sorted(skipped),
        "totals": status_counts(db),
        "blocked": [item for item in blocked if item["slug"] not in accepted],
    }, candidates


def preview_batch(engine: Engine) -> dict:
    with engine.connect() as db:
        preview, _ = read_batch(db)
    return preview


def publish_batch(engine: Engine, confirmed_batch: str) -> int:
    with engine.begin() as db:
        if engine.dialect.name == "sqlite":
            db.exec_driver_sql("BEGIN IMMEDIATE")
        preview, candidates = read_batch(db)
        if preview["batch"] != confirmed_batch:
            raise ValueError("The review batch changed. Reload it before publishing.")
        published_at = stamp()
        for language, digest, scheme in candidates:
            # Claim the reviewed revision before inserting it into the live catalogue.
            claim = update(imports).where(
                imports.c.slug == scheme.slug,
                imports.c.language == language,
                imports.c.digest == digest,
                imports.c.status == "pending",
            ).values(status="published", published_at=published_at)
            if db.execute(claim.returning(imports.c.slug)).scalar_one_or_none() is None:
                raise ValueError("The review batch changed. Reload it before publishing.")
            record = scheme.model_dump()
            record["verified_on"] = published_at.date().isoformat()
            statement = insert_for(engine, schemes).values(slug=scheme.slug, record=record)
            statement = statement.on_conflict_do_nothing(index_elements=[schemes.c.slug])
            if db.execute(statement.returning(schemes.c.slug)).scalar_one_or_none() is None:
                raise ValueError("A scheme was published elsewhere. Reload the batch.")
    return len(candidates)


def publish(engine: Engine, reviewed: ReviewFile, replace: bool) -> None:
    record = reviewed.scheme.model_dump()
    slug = record["slug"]
    with engine.begin() as db:
        if engine.dialect.name == "sqlite":
            db.exec_driver_sql("BEGIN IMMEDIATE")
        row = db.execute(select_import(slug, reviewed.language).with_for_update()).mappings().one_or_none()
        if row is None or row["digest"] != reviewed.source_digest:
            raise ValueError("The staged source is missing or has changed. Generate a fresh review template.")
        if row["status"] != "pending":
            raise ValueError("This source revision has already been published.")
        if record["official_url"] != row["record"]["source_url"]:
            raise ValueError("The official link must match the staged source.")
        published_at = stamp()
        record["verified_on"] = published_at.date().isoformat()

        statement = insert_for(engine, schemes).values(slug=slug, record=record)
        if replace:
            statement = statement.on_conflict_do_update(index_elements=[schemes.c.slug], set_={"record": record})
        else:
            statement = statement.on_conflict_do_nothing(index_elements=[schemes.c.slug])
        if db.execute(statement.returning(schemes.c.slug)).scalar_one_or_none() is None:
            raise ValueError("That scheme is already in the live catalogue. Use --replace only after reviewing the replacement.")
        db.execute(update(imports).where(imports.c.slug == slug, imports.c.language == reviewed.language).values(
            status="published", published_at=published_at,
        ))


def print_json(value):
    print(json.dumps(value, ensure_ascii=True, indent=2, default=str))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("load", help="Load the import file into PostgreSQL for review")
    stage.add_argument("path", nargs="?", type=Path, default=ROOT / "data" / "import-review.jsonl")
    export = commands.add_parser("export", help="Merge local review records into the scheme catalogue")
    export.add_argument("path", nargs="?", type=Path, default=ROOT / "data" / "import-review.jsonl")
    export.add_argument("--out", type=Path, default=ROOT / "database" / "schemes.json")
    check = commands.add_parser("report", help="Explain why counts differ from the JSONL file")
    check.add_argument("path", nargs="?", type=Path, default=ROOT / "data" / "import-review.jsonl")
    commands.add_parser("preview-batch", help="Preview the pending records eligible for bulk publication")
    bulk = commands.add_parser("publish-all", help="Verify and publish the reviewed batch")
    bulk.add_argument("--batch", required=True, help="Batch digest from preview-batch")
    listing = commands.add_parser("list", help="List staged scheme slugs")
    listing.add_argument("--limit", type=int, default=50)
    for command in ("show", "template"):
        item = commands.add_parser(command)
        item.add_argument("slug")
        item.add_argument("--lang", choices=("en", "hi"), default="en")
        if command == "template":
            item.add_argument("--out", type=Path, required=True)
    approval = commands.add_parser("publish", help="Publish an explicitly reviewed scheme file")
    approval.add_argument("path", type=Path)
    approval.add_argument("--replace", action="store_true")
    args = parser.parse_args()

    if args.command == "export":
        try:
            added, backfilled, skipped, total = export_catalogue(args.path, args.out)
        except (ValueError, OSError) as error:
            parser.exit(1, f"{error}\n")
        print(f"Added {added} schemes. Backfilled required documents for {backfilled}. "
              f"Kept {skipped} matching entries. Total: {total}.")
        return

    engine = open_database(database_url())  # the same database the web app uses (SQLite or PostgreSQL)
    try:
        initialize_catalogue(engine)

        if args.command == "load":
            staged, same = load(engine, args.path)
            print(f"Staged {staged} new or changed records. {same} already matched.")
        elif args.command == "report":
            print_json(report(engine, args.path))
        elif args.command == "preview-batch":
            print_json(preview_batch(engine))
        elif args.command == "publish-all":
            if not re.fullmatch(r"[a-f0-9]{64}", args.batch):
                parser.error("--batch must be a digest from preview-batch.")
            print(f"Published {publish_batch(engine, args.batch)} verified schemes.")
        elif args.command == "list":
            if not 1 <= args.limit <= 1000:
                parser.error("--limit must be between 1 and 1000.")
            statement = select(imports.c.slug, imports.c.language, imports.c.status).order_by(
                imports.c.staged_at.desc(), imports.c.slug,
            ).limit(args.limit)
            with engine.connect() as db:
                print_json([dict(row) for row in db.execute(statement).mappings()])
        elif args.command == "show":
            print_json(source_row(engine, args.slug, args.lang))
        elif args.command == "template":
            row = source_row(engine, args.slug, args.lang)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("x", encoding="utf-8") as output:
                json.dump(make_template(row), output, ensure_ascii=False, indent=2)
                output.write("\n")
            print(f"Review template written to {args.out}. Verify the fields before publishing.")
        else:
            record = ReviewFile.model_validate_json(args.path.read_bytes())
            publish(engine, record, args.replace)
            print(f"Published {record.scheme.slug}.")
    except (ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")
    except SQLAlchemyError:
        parser.exit(1, "The database operation failed. Verify DATABASE_URL and that PostgreSQL is running.\n")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
