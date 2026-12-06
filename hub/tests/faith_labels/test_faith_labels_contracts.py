"""Validate the x20 snapshot contract at its wire boundaries."""

import pytest
from fakes.handlers.aigod_faith_labels import active_faith_labels
from pydantic import ValidationError

from aigod.contracts.bridge import FaithLabelsSetArgs, FaithLabelsSetResult


def test_faith_labels_valid_and_defaults() -> None:
    model = FaithLabelsSetArgs(kingdoms={"9223372036854775807": "  " + "🔥" * 48 + " "})
    assert model.kingdoms == {"9223372036854775807": "🔥" * 48}
    assert model.religions == {}
    assert FaithLabelsSetArgs().model_dump() == {"kingdoms": {}, "religions": {}}
    assert FaithLabelsSetResult(kingdoms=0, religions=256).religions == 256


@pytest.mark.parametrize("field", ["kingdoms", "religions"])
async def test_faith_label_decimal_key_forms_share_one_id(field, bridge, fake_world) -> None:
    args = {field: {"7": "Ignis", "007": "Mira", "07": "Last"}}
    expected = {"kingdoms": {}, "religions": {}, field: {"7": "Last"}}
    assert FaithLabelsSetArgs.model_validate(args).model_dump() == expected
    assert await bridge.call("aigod_faith_labels_set", args) == {
        "kingdoms": 0,
        "religions": 0,
        field: 1,
    }
    assert active_faith_labels(fake_world).model_dump() == expected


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
