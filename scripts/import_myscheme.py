"""Download the public myScheme catalogue and its official required documents."""
import argparse
import contextlib
import json
import random
import re
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = "https://www.myscheme.gov.in"
SEARCH = "/api/apisetu/search/schemes"
DETAIL = "/api/apisetu/schemes"
PAGE_SIZE = 100
SLUG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}\Z")
SCHEME_ID = re.compile(r"[a-fA-F0-9]{24}\Z")
RETRYABLE = {429, 500, 502, 503, 504}
RETRYABLE_CODES = {str(code) for code in RETRYABLE}


class Source:
    def __init__(self, client, delay):
        self.client = client
        self.delay = delay
        self.lock = threading.Lock()
        self.resume_at = 0.0

    def get(self, path, params, *, allow_empty=False):
        for attempt in range(5):
            time.sleep(self.delay)
            while True:
                with self.lock:
                    wait = self.resume_at - time.monotonic()
                if wait <= 0:
                    break
                time.sleep(wait + random.uniform(0, 0.25))
            try:
                response = self.client.get(path, params=params)
            except httpx.RequestError:
                if attempt == 4:
                    raise
                time.sleep(2 ** attempt + random.random())
                continue
            if response.status_code in RETRYABLE and attempt < 4:
                retry = response.headers.get("Retry-After", "")
                wait = int(retry) if retry.isdecimal() else 2 ** (attempt + 1)
                if response.status_code == 429:
                    with self.lock:
                        self.resume_at = max(self.resume_at, time.monotonic() + wait)
                else:
                    time.sleep(wait + random.random())
                continue
            response.raise_for_status()
            try:
                payload = response.json()
            except ValueError:
                if attempt < 4:
                    time.sleep(2 ** attempt + random.random())
                    continue
                raise ValueError(f"myScheme returned non-JSON data for {path}") from None
            if not isinstance(payload, dict):
                raise ValueError(f"Unexpected myScheme response for {path}")
            status, code = payload.get("status"), payload.get("statusCode")
            success = str(status).casefold() in {"success", "ok"}
            if not success and str(code) in RETRYABLE_CODES and attempt < 4:
                time.sleep(2 ** attempt + random.random())
                continue
            data = payload.get("data")
            if success and (isinstance(data, dict) or (allow_empty and "data" in payload and data is None)):
                return data
            reason = payload.get("errorDescription") or payload.get("error") or "missing data object"
            raise ValueError(f"myScheme rejected {path} ({code}): {str(reason)[:180]}")
        raise RuntimeError("myScheme retry limit reached")


def matches(fields, state, central):
    if not state and not central:
        return True
    states = {item.casefold() for item in fields.get("beneficiaryState", []) if isinstance(item, str)}
    return bool(state and state.casefold() in states or central and str(fields.get("level")).casefold() == "central")


def discover(source, args, pool):
    def fetch(offset, sort="schemename-asc"):
        result = source.get(SEARCH, {
            "lang": "en", "q": "[]", "keyword": args.keyword, "sort": sort,
            "from": offset, "size": PAGE_SIZE,
        })
        return result["hits"]

    first = fetch(0)
    total = first["page"]["total"]
    if not isinstance(total, int) or total < 0:
        raise ValueError("myScheme did not report a valid total")
    offsets = range(0, max(1, total), PAGE_SIZE)
    hits = {}
    add_page(hits, 0, first, total)
    for offset, result in zip(offsets[1:], pool.map(fetch, offsets[1:]), strict=True):
        add_page(hits, offset, result, total)
    if len(hits) < total:
        # Equal scheme names can move across page boundaries. Reverse the sort to recover them.
        descending = pool.map(lambda offset: fetch(offset, "schemename-desc"), offsets)
        for offset, result in zip(offsets, descending, strict=True):
            add_page(hits, offset, result, total)
    if len(hits) != total:
        raise ValueError(f"Catalogue coverage mismatch: {len(hits)} unique index rows, myScheme reports {total}")

    schemes = {}
    for fields in hits.values():
        schemes.setdefault(fields["slug"], fields)
    counts = Counter(str(fields.get("level", "Unspecified")) for fields in hits.values())
    levels = ", ".join(f"{level}: {count}" for level, count in sorted(counts.items()))
    print(f"Source index: {total} rows ({levels}), {len(schemes)} distinct scheme URLs.", flush=True)
    return [fields for fields in schemes.values() if matches(fields, args.state, args.central)]


def add_page(hits, offset, result, total):
    items, page = result["items"], result["page"]
    if page["from"] != offset or page["total"] != total or len(items) != min(PAGE_SIZE, total - offset):
        raise ValueError(f"myScheme index changed or returned an incomplete page at offset {offset}. Run again to retry.")
    for item in items:
        fields = item["fields"]
        hit_id, slug = item.get("id"), fields.get("slug")
        if not isinstance(hit_id, str) or not hit_id or not isinstance(slug, str) or not SLUG.fullmatch(slug):
            raise ValueError(f"Invalid scheme index row at offset {offset}")
        if hit_id in hits and hits[hit_id]["slug"] != slug:
            raise ValueError(f"myScheme changed an index row at offset {offset}. Run again to retry.")
        hits[hit_id] = fields


def extract(source, fields, lang, previous):
    slug = fields["slug"]
    indexed = fields if len(fields) > 1 or previous is None else previous["search_fields"]
    detail = source.get(DETAIL, {"slug": slug, "lang": lang}, allow_empty=True)
    if detail is None and indexed.get("schemeName"):
        # myScheme lists some cards whose detail API returns success with an explicit null.
        detail = source.get(DETAIL, {"slug": slug, "lang": lang}, allow_empty=True)
    if detail is None and not indexed.get("schemeName"):
        raise ValueError("myScheme published no scheme details")
    return {
        "slug": slug,
        "language": lang,
        "source_url": f"{BASE}/schemes/{slug}",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "review_status": "pending",
        "search_fields": indexed,
        "official_detail": detail_with_documents(source, detail, slug, lang) if detail is not None else None,
    }


def detail_with_documents(source, detail, slug, lang):
    section = detail.get(lang)
    scheme_id = detail.get("_id")
    if (detail.get("slug") != slug or not isinstance(section, dict) or not section.get("basicDetails")
            or not isinstance(scheme_id, str) or not SCHEME_ID.fullmatch(scheme_id)):
        raise ValueError("Missing official detail or scheme ID for this slug and language")
    response = source.get(f"{DETAIL}/{scheme_id}/documents", {"lang": lang}, allow_empty=True)
    documents = {}
    if response is not None:
        if response.get("schemeId") != scheme_id:
            raise ValueError("The required-documents response belongs to a different scheme")
        documents = response.get(lang)
        if documents is None:
            documents = {}
        if not isinstance(documents, dict):
            raise ValueError("Unexpected required-documents format")
    return {**section, "required_documents": documents}


@contextlib.contextmanager
def import_lock(path):
    # The persistent lock file can be reused immediately after a process exits.
    with path.open("a+b") as lock:
        lock.seek(0)
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def read_records(stream, records, *, repair_tail=False):
    while True:
        start = stream.tell()
        line = stream.readline()
        if not line:
            return
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            if repair_tail and not line.endswith(b"\n"):
                stream.seek(start)
                stream.truncate()
                return
            raise
        records[record["slug"], record["language"]] = record
        if repair_tail and not line.endswith(b"\n"):
            stream.write(b"\n")
            stream.flush()


def write_records(path, records):
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="wb") as output:
            temp_path = Path(output.name)
            for record in records.values():
                output.write(encode_record(record))
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def encode_record(record):
    return (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def collect(args, checkpoint):
    records = {}
    if args.out.exists():
        with args.out.open("rb") as stream:
            read_records(stream, records)
    with checkpoint.open("a+b") as journal:
        journal.seek(0)
        read_records(journal, records, repair_tail=True)
        with httpx.Client(
            base_url=BASE, timeout=25, http2=False,
            limits=httpx.Limits(max_connections=args.workers, max_keepalive_connections=args.workers),
            headers={"Accept": "application/json", "User-Agent": "YojanaMitraImporter/2.0"},
        ) as client, ThreadPoolExecutor(max_workers=args.workers) as pool:
            source = Source(client, args.delay)
            fields = [{"slug": slug} for slug in dict.fromkeys(args.slugs)] if args.slugs else discover(source, args, pool)
            requested = {item["slug"] for item in fields}
            ready = {
                slug for (slug, lang), record in records.items()
                if lang == args.lang and slug in requested and "required_documents" in (record["official_detail"] or {})
            }
            pending = [item for item in fields if item["slug"] not in ready]
            if args.limit:
                pending = pending[:args.limit]
            print(f"Matching schemes: {len(requested)}. Already collected with documents checked: {len(ready)}. "
                  f"Fetching: {len(pending)}.", flush=True)
            failures = extracted = 0
            futures = {}
            pending = iter(pending)

            def submit_next():
                item = next(pending, None)
                if item is not None:
                    slug = item["slug"]
                    futures[pool.submit(extract, source, item, args.lang, records.get((slug, args.lang)))] = slug

            for _ in range(args.workers):
                submit_next()
            while futures:
                future = next(as_completed(futures))
                slug = futures.pop(future)
                try:
                    record = future.result()
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
                    print(f"{slug}: {error}", file=sys.stderr, flush=True)
                    failures += 1
                else:
                    journal.write(encode_record(record))
                    journal.flush()
                    records[slug, args.lang] = record
                    ready.add(slug)
                    extracted += 1
                    if extracted % 100 == 0:
                        print(f"Collected {extracted} this run, {len(ready)}/{len(requested)} in the index.", flush=True)
                submit_next()

        if journal.tell() or not args.out.exists():
            write_records(args.out, records)
    checkpoint.unlink(missing_ok=True)
    unavailable = sum(records[slug, args.lang]["official_detail"] is None for slug in ready)
    if unavailable:
        print(f"myScheme advertised {unavailable} pages with no public detail. Kept their index information.", flush=True)
    print(f"Saved {extracted} new or updated records to {args.out}. "
          f"Coverage: {len(ready)}/{len(requested)} matching schemes. Failed: {failures}.", flush=True)
    if not args.state and not args.central and not args.keyword and not args.slugs:
        historical = sum(lang == args.lang and slug not in requested for slug, lang in records)
        if historical:
            print(f"Kept {historical} previously collected schemes outside the current source index.", flush=True)
    return int(failures != 0 or (not args.limit and ready != requested))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", help="Restrict discovery to this state")
    parser.add_argument("--central", action="store_true", help="Include central schemes")
    parser.add_argument("--keyword", default="", help="Search the source for this keyword")
    parser.add_argument("--lang", default="en", choices=("en", "hi"), help="Official detail language")
    parser.add_argument("--limit", type=int, default=0, help="Maximum incomplete schemes to fetch, or 0 for all")
    parser.add_argument("--workers", type=int, default=32, help="Number of concurrent source requests")
    parser.add_argument("--delay", type=float, default=0.05, help="Minimum delay per worker before each request")
    parser.add_argument("--out", type=Path, default=Path("data/import-review.jsonl"))
    parser.add_argument("slugs", nargs="*", help="Optional known slugs to fetch directly")
    args = parser.parse_args()
    if args.limit < 0 or not 1 <= args.workers <= 32 or not 0 <= args.delay < float("inf"):
        parser.error("--limit and --delay must be nonnegative and --workers must be between 1 and 32")
    if any(not SLUG.fullmatch(slug) for slug in args.slugs):
        parser.error("Invalid scheme slug")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with import_lock(args.out.with_suffix(args.out.suffix + ".lock")):
        return collect(args, args.out.with_suffix(args.out.suffix + ".partial"))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Import interrupted. Run the same command to resume.", file=sys.stderr)
        raise SystemExit(130) from None
    except (httpx.HTTPError, KeyError, OSError, ValueError) as error:
        print(f"Import stopped: {error}", file=sys.stderr)
        raise SystemExit(1) from None

