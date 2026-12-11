"""The master key list (backend/keys.json): validation, cleaning and the shipped file."""
import pytest

from layer2 import keys


def test_keys_file_is_validated(tmp_path):
    p = str(tmp_path / "k.json")
    assert keys.load(p) == {t: {"fields": [], "tables": []} for t in keys.TYPES}
    keys.save({"PO": {"fields": [{"key": " PO No ", "aliases": ["PO NO", " "]}]}}, p)
    assert keys.load(p)["PO"]["fields"] == [{"key": "PO No", "aliases": ["PO NO"]}]
    for bad in [{"XX": {}}, {"PO": {"fields": [{"key": ""}]}}, {"PO": {"tables": [{"key": "T", "columns": []}]}},
                {"PO": {"fields": [{"key": "a"}, {"key": "A"}]}}]:
        with pytest.raises(ValueError):
            keys.save(bad, p)


def test_shipped_key_list_is_valid():
    k = keys.load()
    assert set(k) == set(keys.TYPES) and all(k[t]["fields"] for t in keys.TYPES)
