import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "landing_installer", Path(__file__).parents[1] / "deploy/explorer/install_landing.py"
)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


def test_landing_routes_preserve_existing_proxy_limits():
    source = """server {
    listen 8080;
    client_max_body_size 128m;
    location /api/ {
        proxy_pass http://127.0.0.1:7862;
        proxy_read_timeout 3600s;
    }
    location / { try_files $uri /index.html; }
}"""
    result = installer.updated(source)
    assert "location = / {" in result
    assert "location = /index {" in result
    assert "client_max_body_size 128m;" in result
    assert "proxy_read_timeout 3600s;" in result
    assert "location / { try_files $uri /index.html; }" in result
    assert installer.updated(result) == result


def test_custom_exact_root_is_not_overwritten():
    with pytest.raises(ValueError):
        installer.updated("server { location = / { return 200 custom; } }")
