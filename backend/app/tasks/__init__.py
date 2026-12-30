"""Celery application configuration for OntoDraft.

Provides the shared ``celery_app`` instance used by all task modules.
"""

import asyncio

from celery import Celery
from celery.signals import worker_init

from app.config import get_settings
from app.migrations import upgrade_database

settings = get_settings()

celery_app = Celery("ontodraft")

celery_app.config_from_object(
    {
        "broker_url": settings.REDIS_URL,
        "result_backend": settings.REDIS_URL,
        "task_serializer": "json",
        "result_serializer": "json",
        "accept_content": ["json"],
        "timezone": "UTC",
        "enable_utc": True,
        "task_track_started": True,
        "task_acks_late": True,
        "worker_prefetch_multiplier": 1,
        "task_default_queue": "ontodraft",
        "include": ["app.tasks.processing", "app.tasks.auto_ontology", "app.tasks.matching"],
        "task_routes": {
            "app.tasks.processing.process_ontology_task": {"queue": "ontodraft"},
            "app.tasks.auto_ontology.read_auto_ontology_task": {"queue": "ontodraft"},
            "app.tasks.matching.compare_meanings_task": {"queue": "ontodraft"},
        },
    }
)

# Auto-discover task modules
celery_app.autodiscover_tasks(["app.tasks"])

# Explicit task imports so Celery can find them at worker startup
from app.tasks import auto_ontology, matching, processing  # noqa: E402, F401


@worker_init.connect
def _upgrade_database(**_kwargs: object) -> None:
    """The worker starts beside the server, so it cannot count on the server's upgrade."""
    if settings.AUTO_CREATE_TABLES:
        try:
            asyncio.run(upgrade_database(settings.DATABASE_URL))
        except Exception as exc:
            # Celery logs an exception raised here and carries on.
            raise SystemExit(f"The database could not be upgraded: {exc}") from exc
