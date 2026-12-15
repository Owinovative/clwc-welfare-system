"""ASGI config for CLWC IPHCA."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "clwc_project.settings")

application = get_asgi_application()
