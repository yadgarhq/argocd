"""`applications/yadgar.yaml` stays under 200,000 bytes as compact JSON (seeds SD6, P8).

THE BOUND (ADR-1706 SQ5, seeds plan F3). The root Application syncs
`applications/*.yaml` with no `ServerSideApply` option, so Argo's apply is
client-side. A client-side apply writes the whole object, as compact JSON, into
the `kubectl.kubernetes.io/last-applied-configuration` annotation. The apiserver
caps the total size of one object's annotations at 262,144 bytes
(`TotalAnnotationSizeLimitB` in `kubernetes/apimachinery`
`pkg/api/validation/objectmeta.go`). Above that bound the sync fails with
`metadata.annotations: Too long`. The seeds module inlines governed content in
`valuesObject`, so this file grows with it. This gate refuses the file at
200,000 bytes, which keeps a margin under the apiserver bound for the other
annotations and for what Argo adds at apply time (its tracking annotation).

WHAT IS MEASURED: the JSON, not the YAML bytes. The YAML file carries long
comments that the annotation never holds, so the file size is only a proxy. The
gate parses the one YAML document and serialises it with no whitespace
(`separators=(",", ":")`), then counts UTF-8 bytes, not characters.

COUNTED CONSERVATIVELY: `<`, `>` and `&` count 6 bytes each. Go's
`encoding/json` escapes those three characters as `\\u003c`, `\\u003e` and
`\\u0026` by default, and the apply path serialises the object with it. If the
encoder does not escape them, the count is high by 5 bytes for each, which only
makes the gate stricter.

OFFLINE. This gate needs no helm and no network. It sits in `scripts/gates/`
because the seeds plan places it there, so CI's `two-owners` job runs it with
the other gates of the `yadgar` Application.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
APPLICATION = REPO / "applications" / "yadgar.yaml"

# Strictly under this many bytes (ADR-1706 SQ5).
LIMIT_BYTES = 200_000

# Go's encoding/json writes each of these as a 6-byte `\u00XX` escape.
_HTML_ESCAPED = "<>&"


def compact_json_bytes(obj: object) -> int:
    """Return the UTF-8 byte count of `obj` as compact JSON, Go-escaped."""
    text = json.dumps(obj, separators=(",", ":"), ensure_ascii=False, default=str)
    extra = 5 * sum(text.count(c) for c in _HTML_ESCAPED)
    return len(text.encode("utf-8")) + extra


def load_single_document(text: str) -> object:
    """Parse `text` as YAML and return its only document; refuse any other count."""
    docs = [d for d in yaml.safe_load_all(text) if d is not None]
    if len(docs) != 1:
        raise ValueError(f"expected exactly one YAML document, found {len(docs)}")
    return docs[0]


def check_size(obj: object, limit: int = LIMIT_BYTES) -> int:
    """Return the measured size; raise ValueError when it is not under `limit`."""
    size = compact_json_bytes(obj)
    if size >= limit:
        raise ValueError(
            f"applications/yadgar.yaml is {size} bytes as compact JSON; the bound "
            f"is under {limit} (ADR-1706 SQ5). Client-side apply writes the whole "
            "object into the last-applied-configuration annotation, and the "
            "apiserver refuses annotations over 262,144 bytes in total. Move "
            "content out of valuesObject, or record a new bound first."
        )
    return size


def _object_of_size(n: int) -> dict:
    """Build a JSON object whose compact form is exactly `n` bytes."""
    base = compact_json_bytes({"k": ""})
    obj = {"k": "a" * (n - base)}
    assert compact_json_bytes(obj) == n
    return obj


# --- the measure ------------------------------------------------------------


def test_one_byte_under_the_limit_passes():
    assert check_size(_object_of_size(LIMIT_BYTES - 1)) == LIMIT_BYTES - 1


def test_exactly_the_limit_is_refused():
    with pytest.raises(ValueError, match="200000"):
        check_size(_object_of_size(LIMIT_BYTES))


def test_over_the_limit_is_refused_and_names_the_annotation():
    with pytest.raises(ValueError, match="last-applied-configuration"):
        check_size(_object_of_size(LIMIT_BYTES + 1000))


def test_yaml_comments_and_indentation_do_not_count():
    plain = load_single_document("a:\n  b: c\n")
    commented = load_single_document("# " + "x" * 5000 + "\na:\n    b: c  # note\n")
    assert compact_json_bytes(plain) == compact_json_bytes(commented)
    assert compact_json_bytes(plain) == len('{"a":{"b":"c"}}')


def test_non_ascii_counts_in_utf8_bytes():
    # U+00E9 is two bytes in UTF-8, U+20AC three.
    assert compact_json_bytes({"k": "\u00e9\u20ac"}) == len('{"k":""}') + 5


def test_html_characters_count_as_go_escapes():
    assert compact_json_bytes({"k": "<>&"}) == len('{"k":""}') + 18


def test_more_than_one_document_is_refused():
    with pytest.raises(ValueError, match="exactly one"):
        load_single_document("a: 1\n---\nb: 2\n")


# --- the subject ------------------------------------------------------------


def test_yadgar_application_is_under_the_bound():
    obj = load_single_document(APPLICATION.read_text(encoding="utf-8"))
    assert isinstance(obj, dict) and obj.get("kind") == "Application"
    size = check_size(obj)
    # Printed so a green run under `-rP` shows what it measured (ADR-0645).
    print(
        f"size-gate: applications/yadgar.yaml is {size} of {LIMIT_BYTES} bytes "
        f"as compact JSON ({APPLICATION.stat().st_size} bytes of YAML)"
    )
