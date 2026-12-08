"""Parser-Dienst (1.14, C-06): öffentlich eingereichte Bilder dekodiert nur der parser-worker.
Die Tests sprechen den echten Dienst an - entweder PARSER_SOCKET_PATH (docker-compose.tests.yml,
parser-worker-test) oder einen aus ../backend gestarteten Unterprozess (CI)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parents[2] / "backend"


def _fixture_module():
    path = _BACKEND / "tests" / "parser_service_fixture.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("hocx_parser_service_fixture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session", autouse=True)
def parser_service():
    module = _fixture_module()
    if module is None:
        yield None
        return
    process, _path = module.start_parser_service(_BACKEND)
    try:
        yield process
    finally:
        module.stop_parser_service(process)
