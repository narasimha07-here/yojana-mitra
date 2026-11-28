"""Prepare every scheme for the scripted phone flow, once, before any call happens.

The model runs HERE (offline), never during a call. For each scheme it writes:
  name     a short spoken name, per language
  intro    one spoken sentence about the benefit, per language
  keywords everyday words a caller would use for it, per language
  checks   up to 6 yes/no eligibility questions taken from the official bullet list, per language

Commands (run from the project root, GEMINI_API_KEY set, and GEMINI_TIMEOUT=90 because the answers are long):
  python -m backend.enrich_schemes generate [--limit 20] [--only slug ...] [--concurrency 4]
  python -m backend.enrich_schemes sample 10       # print random results so a person can review them
  python -m backend.enrich_schemes apply --all     # copy reviewed results into the live catalogue
  python -m backend.enrich_schemes report          # how many schemes are ready per language
  python -m backend.enrich_schemes all             # generate what is missing, then apply it (used by review-all.ps1)

Results go to data/scheme-enrichment.jsonl first. Nothing reaches callers until you run `apply`.
Age and state are NOT turned into questions: the flow checks them from the structured source data.
"""
import argparse
import asyncio
import hashlib
import json
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select, update

from .config import ROOT, database_url
from .database import initialize_catalogue, open_database, schemes
from .import_review import is_for_individuals, source_text
from .llm import generate_json

LANGUAGES = {
    "en": "English", "te": "Telugu", "hi": "Hindi", "ta": "Tamil", "kn": "Kannada", "ml": "Malayalam",
    "bn": "Bengali", "as": "Assamese", "mr": "Marathi", "gu": "Gujarati", "pa": "Punjabi", "or": "Odia",
}
KEY = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")
MAX_CHECKS = 6
OUT = ROOT / "data" / "scheme-enrichment.jsonl"
SOURCE = ROOT / "data" / "import-review.jsonl"

PROMPT = f"""You prepare spoken phone-call content for an assistant that helps people in India learn about government welfare schemes.
Write for a listener with little schooling: short, plain, everyday words, no jargon, no English words inside non-English sentences except unavoidable names.
Languages (codes): {", ".join(f"{code}={name}" for code, name in LANGUAGES.items())}.

Return ONLY one JSON object:
{{"name": {{"<code>": "short spoken name, at most 6 words"}},
 "intro": {{"<code>": "one spoken sentence, at most 35 words, saying who gets what"}},
 "keywords": {{"<code>": ["3 to 6 everyday words a caller might say when they need this"]}},
 "checks": [{{"key": "snake_case_ascii", "q": {{"<code>": "yes/no question addressed to the caller as 'you'"}}}}]}}

Rules for checks:
- At most {MAX_CHECKS}. Pick the conditions that decide eligibility, merge related bullets, one condition per question.
- Every question must be answerable with yes or no, and YES must mean the condition is met.
- Skip conditions about age and about living in the scheme's state: those are checked separately.
- Never ask for Aadhaar, bank, OTP, phone or any ID number. Asking whether the person HAS a document is fine.
- Rewrite bullets about someone else (for example a missing family member) as a question about the caller's situation.
- Give every name, intro, keyword list and question in ALL {len(LANGUAGES)} languages. Keep numbers as digits.
"""


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "..."


def scheme_brief(record: dict) -> dict:
    detail = record["official_detail"]
    basic, content = detail["basicDetails"], detail.get("schemeContent") or {}
    criteria = detail.get("eligibilityCriteria") or {}
    return {
        "name": basic.get("schemeName", "").strip(),
        "category": [c.get("label") if isinstance(c, dict) else c for c in basic.get("schemeCategory") or []][:3],
        "tags": [t for t in basic.get("tags") or [] if isinstance(t, str)][:10],
        "benefits": clip(source_text(content.get("benefits")), 700),
        "eligibility_bullets": clip(criteria.get("eligibilityDescription_md") or source_text(criteria.get("eligibilityDescription")), 2400),
    }


def digest_of(brief: dict) -> str:
    return hashlib.sha256(json.dumps(brief, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def text_map(value, limit: int) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError("expected an object of language texts")
    result = {}
    for code, text in value.items():
        if code in LANGUAGES and isinstance(text, str) and 1 <= len(text.strip()) <= limit:
            result[code] = " ".join(text.split())
    if "en" not in result:
        raise ValueError("English text is required")
    return result


def validate(raw: dict) -> dict:
    name, intro = text_map(raw.get("name"), 80), text_map(raw.get("intro"), 400)
    keywords = {}
    for code, words in (raw.get("keywords") or {}).items():
        if code in LANGUAGES and isinstance(words, list):
            clean = [w.strip() for w in words if isinstance(w, str) and 1 <= len(w.strip()) <= 40][:8]
            if clean:
                keywords[code] = clean
    checks = []
    for item in (raw.get("checks") or [])[:MAX_CHECKS]:
        if not isinstance(item, dict) or not KEY.fullmatch(str(item.get("key", ""))):
            continue
        if any(c["key"] == item["key"] for c in checks):
            continue
        try:
            checks.append({"key": item["key"], "q": text_map(item.get("q"), 350)})
        except ValueError:
            continue
    complete = [
        code for code in LANGUAGES
        if code in name and code in intro and code in keywords and all(code in c["q"] for c in checks)
    ]
    if "en" not in complete:
        raise ValueError("English content is incomplete")
    return {"name": name, "intro": intro, "keywords": keywords, "checks": checks, "languages": complete}


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


async def generate(args) -> int:
    done = {row["slug"]: row.get("digest") for row in read_jsonl(OUT)}
    queue = []
    for record in read_jsonl(SOURCE):
        slug = record["slug"]
        if args.only and slug not in args.only:
            continue
        if not is_for_individuals(record.get("search_fields") or {}, record["official_detail"]["basicDetails"]):
            continue
        brief = scheme_brief(record)
        if done.get(slug) == digest_of(brief):
            continue
        queue.append((slug, brief))
    if args.limit:
        queue = queue[:args.limit]
    print(f"{len(queue)} schemes to generate.")
    lock, gate, ok, failed = asyncio.Lock(), asyncio.Semaphore(args.concurrency), 0, 0
    OUT.parent.mkdir(parents=True, exist_ok=True)

    async def work(slug: str, brief: dict, stream) -> None:
        nonlocal ok, failed
        async with gate:
            messages = [
                {"role": "system", "content": PROMPT},
                {"role": "user", "content": json.dumps(brief, ensure_ascii=False)},
            ]
            result = await generate_json(messages, validate, max_tokens=3500)
        async with lock:
            if result is None:
                failed += 1
                print(f"{slug}: failed", file=sys.stderr)
                return
            row = {
                "slug": slug, "digest": digest_of(brief), "status": "pending",
                "generated_at": datetime.now(timezone.utc).isoformat(), "enrichment": result[0],
            }
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
            ok += 1
            print(f"{ok}: {slug} ({len(result[0]['languages'])} languages, {len(result[0]['checks'])} checks)")

    with OUT.open("a", encoding="utf-8") as stream:
        await asyncio.gather(*(work(slug, brief, stream) for slug, brief in queue))
    print(f"Generated {ok}. Failed {failed}. Run it again to retry the failures.")
    return int(failed != 0)


def sample(count: int) -> None:
    rows = read_jsonl(OUT)
    for row in random.sample(rows, min(count, len(rows))):
        print(f"\n=== {row['slug']} ({row['status']}, {len(row['enrichment']['languages'])} languages)")
        data = row["enrichment"]
        for code in ("en", "te", "hi"):
            print(f"[{code}] {data['name'].get(code, '-')} | {data['intro'].get(code, '-')}")
        for check in data["checks"]:
            print(f"   {check['key']}: {check['q'].get('en')}  /  {check['q'].get('te', '-')}")


def apply(args) -> int:
    if not args.all and not args.slugs:
        print("Name the slugs to apply, or pass --all after reviewing `sample` output.", file=sys.stderr)
        return 1
    rows = [r for r in read_jsonl(OUT) if r["status"] == "pending" and (args.all or r["slug"] in args.slugs)]
    engine = open_database(database_url())
    applied = missing = 0
    try:
        initialize_catalogue(engine)
        with engine.begin() as db:
            for row in rows:
                record = db.execute(select(schemes.c.record).where(schemes.c.slug == row["slug"])).scalar_one_or_none()
                if record is None:
                    missing += 1  # publish the scheme from the import review first
                    continue
                data = row["enrichment"]
                record = dict(record)
                record.update(
                    questions={c["key"]: c["q"]["en"] for c in data["checks"]},
                    questions_i18n={c["key"]: c["q"] for c in data["checks"]},
                    name_i18n=data["name"], intro_i18n=data["intro"], keywords_i18n=data["keywords"],
                    i18n_languages=data["languages"], enriched_by="model",
                )
                db.execute(update(schemes).where(schemes.c.slug == row["slug"]).values(record=record))
                row["status"] = "applied"
                applied += 1
    finally:
        engine.dispose()
    everything = read_jsonl(OUT)
    changed = {r["slug"]: r["status"] for r in rows if r["status"] == "applied"}
    for row in everything:
        row["status"] = changed.get(row["slug"], row["status"])
    OUT.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in everything), encoding="utf-8")
    print(f"Applied {applied}. Not in the catalogue yet: {missing}.")
    return 0


def report() -> None:
    rows = read_jsonl(OUT)
    per_language = {code: sum(1 for r in rows if code in r["enrichment"]["languages"]) for code in LANGUAGES}
    states = {}
    for row in rows:
        states[row["status"]] = states.get(row["status"], 0) + 1
    print(json.dumps({"schemes": len(rows), "by_status": states, "ready_per_language": per_language}, indent=2))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    gen = commands.add_parser("generate")
    gen.add_argument("--limit", type=int, default=0)
    gen.add_argument("--concurrency", type=int, default=4)
    gen.add_argument("--only", nargs="*", default=[])
    look = commands.add_parser("sample")
    look.add_argument("count", type=int, nargs="?", default=10)
    app = commands.add_parser("apply")
    app.add_argument("--all", action="store_true")
    app.add_argument("slugs", nargs="*")
    commands.add_parser("report")
    commands.add_parser("all", help="generate what is missing, then apply everything")
    args = parser.parse_args()
    if args.command == "generate":
        return asyncio.run(generate(args))
    if args.command == "all":
        asyncio.run(generate(argparse.Namespace(limit=0, concurrency=4, only=[])))
        apply(argparse.Namespace(all=True, slugs=[]))
        report()
        return 0
    if args.command == "sample":
        sample(args.count)
    elif args.command == "apply":
        return apply(args)
    else:
        report()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
