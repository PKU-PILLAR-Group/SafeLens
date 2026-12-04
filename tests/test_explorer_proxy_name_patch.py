import runpy
from pathlib import Path

import pytest

patch = runpy.run_path(
    str(Path(__file__).parents[1] / "deploy/explorer/proxy-name-update/patch_provider.py")
)["patch"]


def test_change_only_provider_name():
    source = (
        Path(__file__).parents[1] / "deploy/explorer/frpc-provider-configurable.toml"
    ).read_text()
    assert patch(source, "safelens-explorer-api") == source.replace(
        'name = "safelens-api"', 'name = "safelens-explorer-api"'
    )


def test_repeated_application_is_idempotent():
    source = (
        Path(__file__).parents[1] / "deploy/explorer/frpc-provider-configurable.toml"
    ).read_text()
    updated = patch(source, "flagsafe-interpretability-api")
    assert patch(updated, "flagsafe-interpretability-api") == updated


def test_multiple_proxies_are_rejected():
    source = '[[proxies]]\nname="one"\ntype="stcp"\n[[proxies]]\nname="two"\ntype="stcp"\n'
    with pytest.raises(ValueError, match="exactly one"):
        patch(source, "new-name")


def test_invalid_name_and_wrong_proxy_type_are_rejected():
    with pytest.raises(ValueError, match="Invalid"):
        patch("", 'name"\nmalicious=true')
    with pytest.raises(ValueError, match="STCP"):
        patch('[[proxies]]\nname="one"\ntype="tcp"\n', "new-name")
