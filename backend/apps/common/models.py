"""Abstract base models used across every app."""
import uuid

from django.db import models
from django.utils import timezone


class UUIDPrimaryKey(models.Model):
    """UUID primary key.

    UUIDs rather than sequential integers because this platform exposes object
    ids to clients, and sequential ids leak customer counts and make enumeration
    trivial. The ledger additionally relies on ids being unguessable to keep
    idempotency keys from colliding across tenants.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(default=timezone.now, editable=False, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class BaseModel(UUIDPrimaryKey, TimeStampedModel):
    """The default base for every model in the project."""

    class Meta(UUIDPrimaryKey.Meta, TimeStampedModel.Meta):
        abstract = True
        ordering = ("-created_at",)


class ArchivableModel(BaseModel):
    """Adds a reversible archive flag.

    Rows are never hard-deleted: GDPR erasure is handled explicitly by
    `apps.kyc` with retention overrides, and financial records are under a
    statutory retention duty that forbids deletion outright.
    """

    archived_at = models.DateTimeField(null=True, blank=True, db_index=True)
    archive_reason = models.CharField(max_length=255, blank=True, default="")

    class Meta(BaseModel.Meta):
        abstract = True

    @property
    def is_archived(self) -> bool:
        return self.archived_at is not None

    def archive(self, reason: str = "") -> None:
        self.archived_at = timezone.now()
        self.archive_reason = reason
        self.save(update_fields=["archived_at", "archive_reason", "updated_at"])
