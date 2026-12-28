"""Read and safely normalize the selected synthetic ITSM dataset."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any
from uuid import UUID

import pyarrow.parquet as pq

from app.ingestion.pipeline import NormalizedDocument, process_documents

DATASET_NAME = "ameau01/synthetic-it-support-tickets"
DATASET_REVISION = "e5ebd6c6bb955c136c9f45b6fe1503d8331d0a91"
DATASET_URL = f"https://huggingface.co/datasets/{DATASET_NAME}"
DATASET_FILES = ("train.parquet", "pii.json", "retention.json")


def _path_parts(path: str) -> list[str | int]:
    parts: list[str | int] = []
    for name, index in re.findall(r"([^\.\[\]]+)|\[(\d+)\]", path):
        parts.append(int(index) if index else name)
    if not parts:
        raise ValueError(f"Unsupported sidecar field path: {path!r}")
    return parts


def _get_at_path(value: Any, parts: list[str | int]) -> Any:
    current = value
    for part in parts:
        current = current[part]
    return current


def _replace_at_path(value: Any, parts: list[str | int], replacement: Any) -> None:
    parent = _get_at_path(value, parts[:-1]) if len(parts) > 1 else value
    parent[parts[-1]] = replacement


def redact_record(
    record: dict[str, Any],
    pii_entries: list[dict[str, Any]],
    retention_entries: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], int, int]:
    """Replace declared PII and restore technical values lost to overlapping spans."""
    cleaned = copy.deepcopy(record)
    replacement_count = 0
    restored_technical_count = 0
    replacements_by_path: dict[str, list[tuple[str, str]]] = {}
    for entry in pii_entries:
        value = entry.get("value")
        replacement = entry.get("expected_after_redaction")
        if not isinstance(value, str) or not value:
            raise ValueError("PII sidecar contains an empty or invalid value")
        if not isinstance(replacement, str) or not replacement:
            raise ValueError("PII sidecar contains an empty or invalid replacement token")

        paths = entry.get("occurrences") or []
        if not paths:
            raise ValueError("PII sidecar entry has no occurrence paths")
        for path in paths:
            replacements_by_path.setdefault(path, []).append((value, replacement))

    for path, pairs in replacements_by_path.items():
        parts = _path_parts(path)
        target = _get_at_path(cleaned, parts)
        if not isinstance(target, str):
            raise ValueError(f"PII sidecar value missing from declared field {path!r}")

        replacements_by_value: dict[str, str] = {}
        for value, replacement in pairs:
            key = value.casefold()
            previous = replacements_by_value.get(key)
            if previous is not None and previous != replacement:
                raise ValueError(f"Conflicting redaction tokens declared for field {path!r}")
            replacements_by_value[key] = replacement
        ordered_values = sorted({value for value, _ in pairs}, key=len, reverse=True)
        pattern = re.compile("|".join(re.escape(value) for value in ordered_values), re.IGNORECASE)

        def replace(match: re.Match[str]) -> str:
            return replacements_by_value[match.group(0).casefold()]

        redacted, count = pattern.subn(replace, target)
        if count == 0:
            raise ValueError(f"PII sidecar value missing from declared field {path!r}")
        _replace_at_path(cleaned, parts, redacted)
        replacement_count += count

    for entry in retention_entries or []:
        value = entry.get("value")
        if not isinstance(value, str) or not value:
            raise ValueError("Retention sidecar contains an empty or invalid value")
        for path in entry.get("occurrences") or []:
            parts = _path_parts(path)
            target = _get_at_path(cleaned, parts)
            if not isinstance(target, str):
                raise ValueError(f"Technical value missing from declared field {path!r}")
            if value.casefold() not in target.casefold():
                _replace_at_path(cleaned, parts, f"{target} [Retained technical detail: {value}]")
                restored_technical_count += 1
    return cleaned, replacement_count, restored_technical_count


def validate_retained_values(record: dict[str, Any], retention_entries: list[dict[str, Any]]) -> int:
    """Ensure each sidecar-listed technical value still appears in its declared field."""
    checked = 0
    for entry in retention_entries:
        value = entry.get("value")
        if not isinstance(value, str) or not value:
            raise ValueError("Retention sidecar contains an empty or invalid value")
        paths = entry.get("occurrences") or []
        if not paths:
            raise ValueError("Retention sidecar entry has no occurrence paths")
        for path in paths:
            target = _get_at_path(record, _path_parts(path))
            if not isinstance(target, str) or value not in target:
                raise ValueError(f"Technical value missing from declared field {path!r}")
            checked += 1
    return checked


def validate_remaining_pii_is_technical(
    record: dict[str, Any],
    pii_entries: list[dict[str, Any]],
    retention_entries: list[dict[str, Any]],
) -> int:
    """Allow a PII string to remain only when it is inside a retained technical value."""
    retained_by_path: dict[str, set[str]] = {}
    for entry in retention_entries:
        for path in entry.get("occurrences") or []:
            retained_by_path.setdefault(path, set()).add(entry["value"])

    remaining = 0
    for entry in pii_entries:
        value = entry["value"]
        for path in entry.get("occurrences") or []:
            target = _get_at_path(record, _path_parts(path))
            if not isinstance(target, str):
                continue
            keep_spans = [
                match.span()
                for keep_value in retained_by_path.get(path, set())
                for match in re.finditer(re.escape(keep_value), target, flags=re.IGNORECASE)
            ]
            for match in re.finditer(re.escape(value), target, flags=re.IGNORECASE):
                if not any(start <= match.start() and match.end() <= end for start, end in keep_spans):
                    raise ValueError(f"PII remains outside retained technical text in field {path!r}")
                remaining += 1
    return remaining


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _step_text(items: Any) -> list[str]:
    if not isinstance(items, list):
        return []
    result: list[str] = []
    for item in items:
        if isinstance(item, dict):
            values = [_text(item.get(key)) for key in ("action", "evidence", "observed_result")]
            line = " — ".join(value for value in values if value)
        else:
            line = _text(item)
        if line:
            result.append(line)
    return result


def normalize_record(record: dict[str, Any]) -> NormalizedDocument:
    ticket = record.get("ticket") or {}
    diagnostics = record.get("diagnostics") or {}
    resolution = record.get("resolution") or {}
    title = _text(ticket.get("submitted_title"))
    description = _text(ticket.get("submitted_description"))
    diagnostic_summary = _text(diagnostics.get("summary"))
    errors = [_text(item) for item in diagnostics.get("observed_errors", []) if _text(item)]
    diagnostic_steps = _step_text(diagnostics.get("steps"))
    correspondence = []
    for turn in record.get("correspondence") or []:
        message = _text((turn or {}).get("message")) if isinstance(turn, dict) else _text(turn)
        if message:
            correspondence.append(message)
    root_cause = _text(record.get("root_cause"))
    resolution_steps = _step_text(resolution.get("steps"))

    sections = [f"Incident: {title}", f"Reported details: {description}"]
    if diagnostic_summary:
        sections.append(f"Diagnostic summary: {diagnostic_summary}")
    if errors:
        sections.append("Observed errors:\n" + "\n".join(f"- {item}" for item in errors))
    if diagnostic_steps:
        sections.append("Troubleshooting steps:\n" + "\n".join(f"- {item}" for item in diagnostic_steps))
    if correspondence:
        sections.append("Ticket correspondence:\n" + "\n".join(f"- {item}" for item in correspondence))
    if root_cause:
        sections.append(f"Recorded root cause: {root_cause}")
    if resolution_steps:
        sections.append("Recorded resolution steps:\n" + "\n".join(f"- {item}" for item in resolution_steps))

    content = "\n\n".join(section for section in sections if section.strip())
    if not title or not content:
        raise ValueError("Incident is missing a title or searchable content")

    metadata = {
        "source": DATASET_NAME,
        "source_revision": DATASET_REVISION,
        "synthetic": True,
        "license": "MIT",
        "record_type": _text(record.get("record_type")) or None,
        "status": _text(record.get("status")) or None,
        "priority": _text(ticket.get("priority")) or None,
        "applications": ticket.get("applications") or [],
        "environment": _text(ticket.get("environment")) or None,
        "sla_plan": _text(ticket.get("sla_plan")) or None,
        "submitted_at": _text(ticket.get("submitted_at")) or None,
    }
    metadata = {key: value for key, value in metadata.items() if value is not None}
    return NormalizedDocument(
        source_id=_text(record.get("record_id")),
        title=title,
        content=content,
        content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        metadata=metadata,
        source_type="huggingface_dataset",
    )


def load_prepared_documents(raw_dir: Path) -> tuple[list[NormalizedDocument], dict[str, int]]:
    rows = pq.read_table(raw_dir / "train.parquet").to_pylist()
    pii_rows = json.loads((raw_dir / "pii.json").read_text(encoding="utf-8"))
    retention_file = json.loads((raw_dir / "retention.json").read_text(encoding="utf-8"))
    retention_rows = retention_file["tickets"]

    by_id = {row.get("record_id"): row for row in rows}
    pii_by_id = {row.get("ticket_id"): row.get("pii_instances", []) for row in pii_rows}
    retention_by_id = {row.get("ticket_id"): row.get("retain_instances", []) for row in retention_rows}
    if len(by_id) != len(rows):
        raise ValueError("Source dataset contains duplicate record IDs")
    if set(by_id) != set(pii_by_id) or set(by_id) != set(retention_by_id):
        raise ValueError("Dataset and redaction sidecars do not contain the same ticket IDs")

    documents: list[NormalizedDocument] = []
    replacements = 0
    restored_technical_count = 0
    residual_pii_count = 0
    retained_occurrences = 0
    for record_id, source_record in by_id.items():
        retention_entries = retention_by_id[record_id]
        try:
            cleaned_record, count, restored_count = redact_record(
                source_record,
                pii_by_id[record_id],
                retention_entries,
            )
            retained_occurrences += validate_retained_values(cleaned_record, retention_entries)
            residual_pii_count += validate_remaining_pii_is_technical(
                cleaned_record,
                pii_by_id[record_id],
                retention_entries,
            )
        except ValueError as exc:
            raise ValueError(f"Dataset record {record_id}: {exc}") from exc
        document = normalize_record(cleaned_record)
        if not document.source_id:
            raise ValueError("Dataset record is missing record_id")
        documents.append(document)
        replacements += count
        restored_technical_count += restored_count

    unique_hashes = len({document.content_hash for document in documents})
    report = {
        "source_records": len(rows),
        "prepared_documents": len(documents),
        "pii_replacements": replacements,
        "technical_occurrences_restored_after_pii_redaction": restored_technical_count,
        "pii_matches_remaining_inside_retained_technical_text": residual_pii_count,
        "retained_technical_occurrences_checked": retained_occurrences,
        "duplicate_content_hashes": len(documents) - unique_hashes,
    }
    return documents, report


def write_jsonl(documents: list[NormalizedDocument], destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="\n") as output:
        for document in documents:
            output.write(json.dumps(document.to_dict(), ensure_ascii=False) + "\n")


def download_dataset(raw_dir: Path) -> None:
    """Download only the pinned source files and sidecars for this dataset."""
    from huggingface_hub import hf_hub_download

    raw_dir.mkdir(parents=True, exist_ok=True)
    for filename in DATASET_FILES:
        hf_hub_download(
            repo_id=DATASET_NAME,
            filename=filename,
            repo_type="dataset",
            revision=DATASET_REVISION,
            local_dir=str(raw_dir),
        )


def ingest_documents(
    documents: list[NormalizedDocument], db, tenant_id: UUID, collection_id: UUID, batch_size: int = 8,
) -> dict[str, Any]:
    """Run the dataset adapter through the shared ingestion pipeline."""
    from app.models.collection import Collection
    from app.models.content import IngestionJob
    from app.models.identity import utc_now

    collection = db.get(Collection, collection_id)
    if collection is None or collection.tenant_id != tenant_id:
        raise ValueError("Collection does not belong to the requested tenant")
    job = IngestionJob(
        tenant_id=tenant_id, collection_id=collection_id, source=DATASET_NAME,
        status="running", total_records=len(documents), started_at=utc_now(),
    )
    db.add(job)
    db.commit()
    job_id = job.id
    try:
        skipped = process_documents(db, collection, job, documents, batch_size)
        job.status = "completed" if job.failed_records == 0 else "completed_with_errors"
    except (Exception, KeyboardInterrupt) as exc:
        db.rollback()
        job = db.get(IngestionJob, job_id)
        job.status = "cancelled" if isinstance(exc, KeyboardInterrupt) else "failed"
        raise
    finally:
        job.finished_at = utc_now()
        db.commit()
    return {
        "job_id": str(job.id), "total_records": len(documents), "processed_records": job.processed_records,
        "failed_records": job.failed_records, "skipped_unchanged": skipped, "status": job.status,
    }
