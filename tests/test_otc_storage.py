import json

import pytest

from qawi_bot.otc_storage import load_otc_data, save_otc_data


def test_otc_storage_round_trip_and_caps_history(tmp_path):
    path = tmp_path / "nested" / "otc_closes.json"
    values = list(range(1, 75))

    save_otc_data(path, {"EUR/USD": values})

    assert load_otc_data(path) == {"EUR/USD": [float(x) for x in values[-60:]]}
    assert not path.with_name(path.name + ".tmp").exists()


@pytest.mark.parametrize("bad_value", [True, 0, -1, float("inf"), float("nan"), "1.25"])
def test_otc_storage_rejects_invalid_closes(tmp_path, bad_value):
    path = tmp_path / "otc_closes.json"

    with pytest.raises(ValueError):
        save_otc_data(path, {"EUR/USD": [1.1, bad_value]})

    assert not path.exists()


def test_otc_storage_rejects_corrupt_file_without_overwriting_it(tmp_path):
    path = tmp_path / "otc_closes.json"
    original = '{"EUR/USD": [1.1, "bad"]}'
    path.write_text(original, encoding="utf-8")

    with pytest.raises(ValueError):
        load_otc_data(path)

    assert path.read_text(encoding="utf-8") == original


def test_otc_storage_rejects_non_object_json(tmp_path):
    path = tmp_path / "otc_closes.json"
    path.write_text(json.dumps([1.1, 1.2]), encoding="utf-8")

    with pytest.raises(ValueError):
        load_otc_data(path)


def test_otc_storage_cleans_temp_file_after_replace_failure(tmp_path, monkeypatch):
    import qawi_bot.otc_storage as storage

    path = tmp_path / "otc_closes.json"

    def fail_replace(_source, _target):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(storage.os, "replace", fail_replace)
    with pytest.raises(OSError):
        save_otc_data(path, {"EUR/USD": [1.1, 1.2]})

    assert not path.exists()
    assert not path.with_name(path.name + ".tmp").exists()
