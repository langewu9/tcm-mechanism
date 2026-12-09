"""Serve a cached knowledge catalog snapshot on the home page."""

import logging
from time import time

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Q
from kombu.exceptions import OperationalError

from ..models import KnowledgeEntity

logger = logging.getLogger(__name__)
SNAPSHOT_KEY = "home-stats:v1"
REFRESH_INTERVAL = 15 * 60
REFRESH_LOCK_TIMEOUT = 2 * 60


def _collect_snapshot():
    entity_type = KnowledgeEntity.EntityType
    counts = KnowledgeEntity.objects.filter(is_active=True).filter(
        Q(source_release__isnull=True) | Q(source_release__source__enabled=True)
    ).aggregate(
        herbs=Count("id", filter=Q(entity_type=entity_type.HERB)),
        compounds=Count("id", filter=Q(entity_type=entity_type.COMPOUND)),
        targets=Count("id", filter=Q(entity_type__in=[entity_type.PROTEIN, entity_type.GENE])),
        pathways=Count("id", filter=Q(entity_type=entity_type.PATHWAY)),
    )
    return {"counts": counts, "collected_at": time()}


def refresh_home_stats():
    cache.set(SNAPSHOT_KEY, _collect_snapshot(), timeout=None)


def get_home_stats():
    if not settings.CACHE_URL:
        return cache.get_or_set(SNAPSHOT_KEY, _collect_snapshot, REFRESH_INTERVAL)["counts"]

    snapshot = cache.get_or_set(SNAPSHOT_KEY, _collect_snapshot, timeout=None)
    if time() - snapshot["collected_at"] >= REFRESH_INTERVAL and cache.add(
        f"{SNAPSHOT_KEY}:refreshing", True, timeout=REFRESH_LOCK_TIMEOUT
    ):
        from ..tasks import refresh_home_stats_task

        try:
            refresh_home_stats_task.apply_async(expires=REFRESH_LOCK_TIMEOUT, retry=False)
        except OperationalError:
            logger.warning("Could not queue a home stats refresh")
    return snapshot["counts"]
