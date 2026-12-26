import pytest

from app.ingestion.ameau_dataset import (
    normalize_record,
    redact_record,
    validate_remaining_pii_is_technical,
    validate_retained_values,
)


def test_redaction_replaces_only_declared_nested_field():
    record = {
        "ticket": {"submitted_description": "Contact Alex at alex@example.test"},
        "resolution": {"steps": ["Keep the technical hostname alex.internal"]},
    }
    cleaned, replacements, collisions = redact_record(record, [{
        "value": "Alex",
        "expected_after_redaction": "<PERSON>",
        "occurrences": ["ticket.submitted_description"],
    }])

    assert "<PERSON>" in cleaned["ticket"]["submitted_description"]
    assert "alex.internal" in cleaned["resolution"]["steps"][0]
    assert record["ticket"]["submitted_description"].startswith("Contact Alex")
    assert replacements == 2
    assert collisions == 0


def test_redaction_rejects_sidecar_path_that_does_not_match():
    with pytest.raises(ValueError, match="missing from declared field"):
        redact_record(
            {"description": "A database timed out"},
            [{"value": "Alex", "expected_after_redaction": "<PERSON>", "occurrences": ["description"]}],
        )


def test_retention_check_keeps_technical_evidence():
    record = {"diagnostics": {"summary": "Event 4740 appeared on DC-01"}}
    checked = validate_retained_values(record, [{
        "value": "4740",
        "occurrences": ["diagnostics.summary"],
    }])

    assert checked == 1


def test_pii_left_inside_retained_technical_value_is_reported():
    record = {"description": "Contact Alex; host: alex.internal"}
    pii = [{"value": "Alex", "expected_after_redaction": "<PERSON>", "occurrences": ["description"]}]
    retained = [{"value": "alex.internal", "occurrences": ["description"]}]
    cleaned, _, _ = redact_record(record, pii, retained)

    assert validate_remaining_pii_is_technical(cleaned, pii, retained) == 1


def test_pii_left_outside_retained_technical_value_is_rejected():
    with pytest.raises(ValueError, match="PII remains outside"):
        validate_remaining_pii_is_technical(
            {"description": "Contact Alex"},
            [{"value": "Alex", "occurrences": ["description"]}],
            [],
        )


def test_normalizer_returns_provenance_and_searchable_resolution():
    document = normalize_record({
        "record_id": "INC-TEST-001",
        "record_type": "incident",
        "status": "closed",
        "ticket": {
            "submitted_title": "Database timeout",
            "submitted_description": "API requests timed out.",
            "priority": "high",
            "applications": ["PostgreSQL"],
        },
        "diagnostics": {"summary": "Connection pool was exhausted."},
        "root_cause": "Pool size was too small.",
        "resolution": {"steps": ["Increase pool size and monitor usage."]},
    })

    assert document.source_id == "INC-TEST-001"
    assert document.metadata["synthetic"] is True
    assert "Connection pool was exhausted" in document.content
    assert "Increase pool size" in document.content
    assert len(document.content_hash) == 64

