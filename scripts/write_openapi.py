"""Writes the HTTP API's description, which the admin console generates its types from."""

import json
from pathlib import Path
from unittest.mock import Mock

from knowledge_base.infra.rest_admin_api import add_admin_routes
from knowledge_base.infra.rest_api import create_app

app = create_app(Mock(), Mock(), "", [])
add_admin_routes(app, Mock(), "", Mock())
description = json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
Path("api/openapi/knowledge-base.json").write_text(description, encoding="utf-8", newline="\n")
