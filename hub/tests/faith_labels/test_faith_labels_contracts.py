"""Validate the x20 snapshot contract at its wire boundaries."""

import pytest
from pydantic import ValidationError

from aigod.contracts.bridge import FaithLabelsSetArgs, FaithLabelsSetResult


def test_faith_labels_valid_and_defaults() -> None:
    model = FaithLabelsSetArgs(kingdoms={"9223372036854775807": "  " + "🔥" * 48 + " "})
    assert model.kingdoms == {"9223372036854775807": "🔥" * 48}
    assert model.religions == {}
    assert FaithLabelsSetArgs().model_dump() == {"kingdoms": {}, "religions": {}}
    assert FaithLabelsSetResult(kingdoms=0, religions=256).religions == 256


@pytest.mark.parametrize("key", ["0", "-1", "abc", "9223372036854775808", "+1", "١", "1\0"])
def test_faith_labels_bad_key(key: str) -> None:
    with pytest.raises(ValidationError):
        FaithLabelsSetArgs(kingdoms={key: "Ignis"})


@pytest.mark.parametrize(
    "label", ["x" * 97, "🔥" * 48 + "x", " ", "a\nb", "a\u0085b", "a<b", "a>b"]
)
def test_faith_labels_bad_text(label: str) -> None:
    with pytest.raises(ValidationError):
        FaithLabelsSetArgs(religions={"1": label})


@pytest.mark.parametrize("field", ["kingdoms", "religions"])
def test_faith_labels_entry_limit(field: str) -> None:
    labels = {str(i): "Ignis" for i in range(1, 257)}
    FaithLabelsSetArgs.model_validate({field: labels})
    with pytest.raises(ValidationError):
        FaithLabelsSetArgs.model_validate({field: {**labels, "257": "Mira"}})


def test_faith_label_counts_are_nonnegative() -> None:
    with pytest.raises(ValidationError):
        FaithLabelsSetResult(kingdoms=-1, religions=0)
