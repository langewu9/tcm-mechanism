from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from apps.core.models import EvidenceRelation, SourceRelease


class Command(BaseCommand):
    help = "Separate herb-workbook context from source-less disease-target rows without deleting raw records."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Apply the reclassification. Without this flag the command only reports counts.",
        )

    def handle(self, *args, **options):
        releases = list(SourceRelease.objects.filter(
            source__slug="disease-targets",
            metadata__filename="combined_results.xlsx",
        ).select_related("source"))
        if len(releases) != 1:
            raise CommandError(
                f"Expected exactly one disease-targets/combined_results.xlsx release; found {len(releases)}."
            )
        release = releases[0]
        direct_rows = EvidenceRelation.objects.filter(
            source_release=release,
            relation_type="disease_target",
        )
        blank_rows = direct_rows.filter(Q(metadata__source_file__isnull=True) | Q(metadata__source_file=""))
        source_file_rows = direct_rows.exclude(pk__in=blank_rows.order_by().values("pk"))
        context_count = source_file_rows.count()
        direct_count = direct_rows.count()
        blank_count = blank_rows.count()

        self.stdout.write(f"Release: {release.source.slug} / {release.version}")
        self.stdout.write(f"Current disease_target rows: {direct_count}")
        self.stdout.write(f"Rows with source_file reclassified as herb context: {context_count}")
        self.stdout.write(f"Rows without source_file quarantined as unverified: {blank_count}")
        if not options["apply"]:
            self.stdout.write(self.style.WARNING("Dry run only. Pass --apply to reclassify; raw source rows remain unchanged."))
            return
        if not context_count and not blank_count:
            self.stdout.write("No rows require reclassification.")
            return

        with transaction.atomic():
            changed = source_file_rows.update(relation_type="disease_target_herb_context")
            quarantined = blank_rows.update(relation_type="disease_target_unverified")
            if changed != context_count or quarantined != blank_count:
                raise CommandError(
                    f"Expected context/unverified counts {context_count}/{blank_count}; changed {changed}/{quarantined}."
                )

        remaining = direct_rows.count()
        if remaining != direct_count - context_count - blank_count:
            raise CommandError(
                f"Post-update count mismatch: expected {direct_count - context_count - blank_count} direct rows, found {remaining}."
            )
        self.stdout.write(self.style.SUCCESS(
            f"Reclassified {changed} contextual rows and quarantined {quarantined} source-less rows; "
            f"{remaining} direct rows remain. All raw source rows were retained."
        ))
