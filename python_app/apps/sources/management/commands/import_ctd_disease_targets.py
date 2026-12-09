"""Import CTD's curated human gene–disease evidence and MEDIC vocabulary.

The default mode is a read-only preview. Only the manually curated CTD subset
is accepted; Gene IDs must occur in the versioned NCBI Homo sapiens reference.
"""
import csv
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.core.models import (
    CanonicalIdentifier,
    DataSource,
    EvidenceRelation,
    KnowledgeEntity,
    SourceEntityMapping,
    SourceRecord,
    SourceRelease,
)


SOURCE_SLUG = "ctd"
CTD_URL = "https://ctdbase.org/"
ASSOCIATION_URL = "https://ctdbase.org/reports/CTD_curated_genes_diseases.tsv.gz"
DISEASE_URL = "https://ctdbase.org/reports/CTD_diseases.obo.gz"
NCBI_GENE_URL = "https://ftp.ncbi.nlm.nih.gov/gene/DATA/GENE_INFO/Mammalia/Homo_sapiens.gene_info.gz"
CTD_CITATION = (
    "Davis AP et al. Comparative Toxicogenomics Database's 20th anniversary: update 2025. "
    "Nucleic Acids Research. 2025;53(D1):D1328-D1334. doi:10.1093/nar/gkae883."
)
EXPECTED_GENE_INFO_COLUMNS = [
    "#tax_id", "GeneID", "Symbol", "LocusTag", "Synonyms", "dbXrefs", "chromosome",
    "map_location", "description", "type_of_gene", "Symbol_from_nomenclature_authority",
    "Full_name_from_nomenclature_authority", "Nomenclature_status", "Other_designations",
    "Modification_date", "Feature_type",
]
SYNONYM_RE = re.compile(r'^"((?:[^"\\]|\\.)*)"\s+EXACT(?:\s|$)')


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_human_genes(path):
    genes = {}
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if reader.fieldnames != EXPECTED_GENE_INFO_COLUMNS:
            raise ValueError("NCBI Homo sapiens gene_info columns do not match the expected schema.")
        for row in reader:
            if row["#tax_id"] != "9606":
                continue
            gene_id = row["GeneID"].strip()
            if not gene_id.isdigit() or gene_id == "0" or gene_id in genes:
                raise ValueError(f"Invalid or duplicate human NCBI Gene ID: {gene_id!r}")
            symbol = row["Symbol_from_nomenclature_authority"].strip()
            symbol = symbol if symbol not in {"", "-"} else row["Symbol"].strip()
            full_name = row["Full_name_from_nomenclature_authority"].strip()
            full_name = full_name if full_name not in {"", "-"} else row["description"].strip()
            genes[gene_id] = {
                "symbol": (symbol or f"Gene {gene_id}")[:100],
                "label": (full_name or symbol or f"NCBI Gene {gene_id}")[:300],
            }
    if len(genes) < 100_000:
        raise ValueError(f"NCBI human gene reference is unexpectedly small: {len(genes):,} records.")
    return genes


def _parse_synonym(value):
    match = SYNONYM_RE.match(value)
    if not match:
        return ""
    encoded = '"' + match.group(1) + '"'
    try:
        return json.loads(encoded).strip()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return match.group(1).replace('\\"', '"').replace("\\\\", "\\").strip()


def _read_medic(path):
    terms = []
    current = None

    def finish(term):
        if term and term.get("id") and term.get("name") and term.get("is_obsolete") != ["true"]:
            terms.append({
                "id": term["id"][0],
                "name": term["name"][0].strip(),
                "alt_ids": sorted(set(term.get("alt_id", []))),
                "synonyms": sorted({name for raw in term.get("synonym", [])
                    if (name := _parse_synonym(raw))}),
                "definition": term.get("def", [""])[0],
            })

    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for raw in handle:
            line = raw.rstrip("\r\n")
            if line == "[Term]":
                finish(current)
                current = defaultdict(list)
            elif line.startswith("["):
                finish(current)
                current = None
            elif current is not None and ": " in line and not line.startswith("!"):
                key, value = line.split(": ", 1)
                if key in {"id", "name", "alt_id", "synonym", "def", "is_obsolete"}:
                    current[key].append(value)
    finish(current)

    by_id = {term["id"]: term for term in terms}
    alt_to_ids = defaultdict(set)
    for term in terms:
        for alt_id in term["alt_ids"]:
            alt_to_ids[alt_id].add(term["id"])
    return by_id, alt_to_ids


def _load_snapshot(association_path, disease_path, gene_info_path):
    human_genes = _read_human_genes(gene_info_path)
    terms, alt_to_ids = _read_medic(disease_path)
    disease_rows = defaultdict(list)
    aliases = defaultdict(set)
    counts = Counter()
    direct_evidence_counts = Counter()
    gene_ids = set()
    pubmed_ids = set()
    release_date = ""
    with gzip.open(disease_path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("date: "):
                raw_date = line.partition(": ")[2].strip().split()[0]
                day, month, year = raw_date.split(":")
                release_date = f"{year}-{month}-{day}"
                break
    if not release_date:
        raise ValueError("CTD MEDIC vocabulary does not declare a release date.")

    with gzip.open(association_path, "rt", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t")
        for line_number, row in enumerate(reader, 1):
            if not row or row[0].startswith("#"):
                continue
            counts["sourceRows"] += 1
            if len(row) != 7:
                raise ValueError(f"Unexpected CTD curated row width at line {line_number}: {len(row)} columns.")
            symbol, gene_id, disease_name, disease_id, direct_evidence, inference_chemical, pmids = row
            gene_id = gene_id.strip()
            disease_id = disease_id.strip()
            direct_evidence = direct_evidence.strip()
            if not gene_id.isdigit() or not disease_id or not direct_evidence:
                counts["invalidOrNotDirect"] += 1
                continue
            if gene_id not in human_genes:
                counts["nonHumanOrUnverifiedTaxon"] += 1
                continue
            canonical_ids = {disease_id} if disease_id in terms else set(alt_to_ids.get(disease_id, set()))
            if len(canonical_ids) != 1:
                counts["unmappedOrAmbiguousDiseaseId"] += 1
                continue
            canonical_id = next(iter(canonical_ids))
            term = terms[canonical_id]
            row_data = {
                "line": line_number,
                "geneId": gene_id,
                "sourceGeneSymbol": symbol.strip(),
                "diseaseId": canonical_id,
                "sourceDiseaseId": disease_id,
                "sourceDiseaseName": disease_name.strip(),
                "directEvidence": direct_evidence,
                "inferenceChemicalName": inference_chemical.strip(),
                "pubMedIds": [item for item in pmids.split("|") if item],
            }
            disease_rows[canonical_id].append(row_data)
            gene_ids.add(gene_id)
            aliases[canonical_id].add(term["name"])
            aliases[canonical_id].update(term["synonyms"])
            if disease_name.strip():
                aliases[canonical_id].add(disease_name.strip())
            direct_evidence_counts[direct_evidence] += 1
            pubmed_ids.update(row_data["pubMedIds"])
            counts["humanCuratedRows"] += 1

    if not disease_rows or not gene_ids:
        raise ValueError("No CTD records passed disease-ID and human-species validation.")

    alias_owners = defaultdict(set)
    alias_labels = defaultdict(set)
    for disease_id, labels in aliases.items():
        for label in labels:
            normalized = " ".join(label.casefold().split())
            if normalized and len(label) <= 300:
                alias_owners[normalized].add(disease_id)
                alias_labels[normalized].add(label.strip())
    unique_aliases = {
        normalized: sorted(alias_labels[normalized])[0]
        for normalized, owners in alias_owners.items()
        if len(owners) == 1
    }
    counts["medicTermsReferenced"] = len(disease_rows)
    counts["uniqueHumanGenes"] = len(gene_ids)
    counts["uniqueExactDiseaseNames"] = len(unique_aliases)
    counts["ambiguousDiseaseNames"] = sum(len(owners) > 1 for owners in alias_owners.values())
    counts["uniquePubMedIds"] = len(pubmed_ids)
    return {
        "releaseDate": release_date,
        "humanGenes": human_genes,
        "terms": terms,
        "diseaseRows": disease_rows,
        "aliases": unique_aliases,
        "aliasOwners": alias_owners,
        "counts": dict(counts),
        "directEvidenceCounts": dict(direct_evidence_counts),
        "geneIds": gene_ids,
        "associationSha256": _sha256(association_path),
        "diseaseSha256": _sha256(disease_path),
        "geneInfoSha256": _sha256(gene_info_path),
        "associationBytes": Path(association_path).stat().st_size,
        "diseaseBytes": Path(disease_path).stat().st_size,
        "geneInfoBytes": Path(gene_info_path).stat().st_size,
    }


def _disease_ctd_url(disease_id):
    return f"https://ctdbase.org/detail.go?type=disease&acc={disease_id}"


def _gene_ctd_url(gene_id):
    return f"https://ctdbase.org/detail.go?type=gene&acc={gene_id}"


def _publish(snapshot):
    version = snapshot["releaseDate"]
    checksum = hashlib.sha256((snapshot["associationSha256"] + snapshot["diseaseSha256"]
        + snapshot["geneInfoSha256"]).encode("ascii")).hexdigest()
    metadata = {
        "connector": "ctd-curated-disease-targets-v1",
        "filename": "CTD_curated_genes_diseases.tsv.gz",
        "diseaseVocabulary": "CTD_diseases.obo.gz",
        "geneSpeciesReference": "NCBI Homo_sapiens.gene_info.gz",
        "diseaseAssociationReviewed": True,
        "diseaseAssociationReviewBasis": "CTD manually curated gene-disease records with non-empty DirectEvidence; NCBI Gene ID matched to TaxID 9606.",
        "evidencePolicy": "Curated direct evidence only; inferred gene-disease relationships are not imported.",
        "licenseRequirements": ["non-commercial use", "cite CTD", "link CTD pages from online application contexts"],
        "citation": CTD_CITATION,
        "datasets": [
            {"name": "CTD curated gene-disease associations", "url": ASSOCIATION_URL,
                "sha256": snapshot["associationSha256"], "bytes": snapshot["associationBytes"]},
            {"name": "CTD MEDIC disease vocabulary", "url": DISEASE_URL,
                "sha256": snapshot["diseaseSha256"], "bytes": snapshot["diseaseBytes"]},
            {"name": "NCBI Homo sapiens gene_info", "url": NCBI_GENE_URL,
                "sha256": snapshot["geneInfoSha256"], "bytes": snapshot["geneInfoBytes"]},
        ],
        "importSummary": snapshot["summary"],
        "directEvidenceCounts": snapshot["directEvidenceCounts"],
    }

    with transaction.atomic():
        source, _ = DataSource.objects.get_or_create(
            slug=SOURCE_SLUG,
            defaults={
                "name": "Comparative Toxicogenomics Database (CTD)",
                "description": "CTD 人工整理的疾病—基因直接证据与 MEDIC 疾病词表。",
                "access_mode": DataSource.AccessMode.DOWNLOAD,
                "documentation_url": CTD_URL,
                "license_note": (
                    "CTD terms: non-commercial use; cite CTD in publications/software; "
                    "online applications must link to applicable CTD records. Commercial use requires a CTD license."
                ),
            },
        )
        source = DataSource.objects.select_for_update().get(pk=source.pk)
        source.name = "Comparative Toxicogenomics Database (CTD)"
        source.description = "CTD 人工整理的疾病—基因直接证据与 MEDIC 疾病词表。"
        source.access_mode = DataSource.AccessMode.DOWNLOAD
        source.documentation_url = CTD_URL
        source.license_note = (
            "CTD terms: non-commercial use; cite CTD in publications/software; "
            "online applications must link to applicable CTD records. Commercial use requires a CTD license."
        )
        source.enabled = True
        source.configuration = {**source.configuration, "connector": "ctd-curated-disease-targets-v1",
            "citation": CTD_CITATION, "curatedOnly": True, "taxonId": "9606"}
        source.save()

        release, created = SourceRelease.objects.get_or_create(
            source=source,
            version=version,
            defaults={"checksum_sha256": checksum, "metadata": {**metadata, "importState": "building"}},
        )
        if not created:
            if release.checksum_sha256 != checksum:
                raise ValueError("CTD release date already exists with a different dataset checksum.")
            if release.published_at is not None and release.metadata.get("importState") == "published":
                return {**release.metadata.get("importSummary", {}), "releaseId": release.pk,
                    "version": release.version, "applied": True, "alreadyPublished": True}
            raise ValueError("An incomplete CTD release exists; refusing to append to a partial snapshot.")

        disease_ids = sorted(snapshot["diseaseRows"])
        disease_entities = {
            entity.stable_id: entity
            for entity in KnowledgeEntity.objects.filter(
                entity_type=KnowledgeEntity.EntityType.DISEASE,
                stable_id__in=[f"ctd-medic:{disease_id}" for disease_id in disease_ids],
            )
        }
        new_diseases = []
        for disease_id in disease_ids:
            stable_id = f"ctd-medic:{disease_id}"
            if stable_id in disease_entities:
                continue
            term = snapshot["terms"][disease_id]
            new_diseases.append(KnowledgeEntity(
                entity_type=KnowledgeEntity.EntityType.DISEASE,
                stable_id=stable_id,
                label=term["name"][:300],
                taxon_key="unknown",
                source_release=release,
                synonyms=sorted(set(term["synonyms"]))[:500],
                metadata={"namespace": "CTD_MEDIC", "identifier": disease_id,
                    "altIds": term["alt_ids"], "definition": term["definition"][:2000]},
            ))
        KnowledgeEntity.objects.bulk_create(new_diseases, batch_size=1000)
        for entity in KnowledgeEntity.objects.filter(
            entity_type=KnowledgeEntity.EntityType.DISEASE,
            stable_id__in=[f"ctd-medic:{disease_id}" for disease_id in disease_ids],
        ).iterator(chunk_size=2000):
            disease_entities[entity.stable_id] = entity

        gene_ids = sorted(snapshot["geneIds"], key=int)
        gene_entities = {
            entity.stable_id: entity
            for entity in KnowledgeEntity.objects.filter(
                entity_type=KnowledgeEntity.EntityType.GENE,
                stable_id__in=[f"ncbi-gene:9606:{gene_id}" for gene_id in gene_ids],
            )
        }
        new_genes = []
        for gene_id in gene_ids:
            stable_id = f"ncbi-gene:9606:{gene_id}"
            gene = snapshot["humanGenes"][gene_id]
            if stable_id in gene_entities:
                entity = gene_entities[stable_id]
                if entity.taxon_key != "9606":
                    raise ValueError(f"Existing NCBI Gene entity has incompatible taxon: {gene_id}")
                continue
            new_genes.append(KnowledgeEntity(
                entity_type=KnowledgeEntity.EntityType.GENE,
                stable_id=stable_id,
                label=gene["label"],
                taxon_key="9606",
                identity_status="identifier_bound",
                organism="Homo sapiens",
                metadata={"source": "NCBI Gene", "sourceIdentifier": gene_id,
                    "symbol": gene["symbol"], "speciesVerification": "ncbi_gene_info_taxid_9606"},
            ))
        KnowledgeEntity.objects.bulk_create(new_genes, batch_size=1000)
        for entity in KnowledgeEntity.objects.filter(
            entity_type=KnowledgeEntity.EntityType.GENE,
            stable_id__in=[f"ncbi-gene:9606:{gene_id}" for gene_id in gene_ids],
        ).iterator(chunk_size=2000):
            gene_entities[entity.stable_id] = entity

        existing_bindings = {
            item.identifier: item
            for item in CanonicalIdentifier.objects.filter(
                entity_type=KnowledgeEntity.EntityType.GENE,
                namespace="entrez",
                identifier__in=gene_ids,
                taxon_key="9606",
                scope="ctd",
            )
        }
        bindings = []
        for gene_id in gene_ids:
            entity = gene_entities[f"ncbi-gene:9606:{gene_id}"]
            old = existing_bindings.get(gene_id)
            if old:
                if old.entity_id != entity.pk:
                    raise ValueError(f"CTD NCBI Gene ID binding conflicts with an existing entity: {gene_id}")
                continue
            bindings.append(CanonicalIdentifier(
                entity=entity,
                entity_type=KnowledgeEntity.EntityType.GENE,
                namespace="entrez",
                identifier=gene_id,
                taxon_key="9606",
                scope="ctd",
                source=source,
                match_method="exact_ncbi_gene_id_taxid_9606",
            ))
        CanonicalIdentifier.objects.bulk_create(bindings, batch_size=1000)

        disease_aliases = []
        alias_owners = snapshot["aliasOwners"]
        for normalized, label in snapshot["aliases"].items():
            disease_id = next(iter(alias_owners[normalized]))
            disease_aliases.append(SourceEntityMapping(
                source_release=release,
                source_entity_id="ctd-name:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:40],
                source_label=label[:300],
                entity_type=KnowledgeEntity.EntityType.DISEASE,
                namespace="ctd_medic_name",
                taxon_key="unknown",
                entity=disease_entities[f"ctd-medic:{disease_id}"],
                status="mapped",
                match_method="unique_exact_ctd_medic_name_or_synonym",
                metadata={"ctdDiseaseId": disease_id, "mappingBasis": "unique_exact_name_or_EXACT_synonym"},
            ))
        SourceEntityMapping.objects.bulk_create(disease_aliases, batch_size=1000)

        record_objects = []
        relation_data = []
        for disease_id in disease_ids:
            disease_entity = disease_entities[f"ctd-medic:{disease_id}"]
            for row in snapshot["diseaseRows"][disease_id]:
                record_id = f"line:{row['line']:08d}"
                payload = {
                    "dataset": "CTD_curated_genes_diseases.tsv.gz",
                    "row": row["line"],
                    "geneSymbol": row["sourceGeneSymbol"],
                    "ncbiGeneId": row["geneId"],
                    "diseaseName": row["sourceDiseaseName"],
                    "diseaseId": row["sourceDiseaseId"],
                    "directEvidence": row["directEvidence"],
                    "inferenceChemicalName": row["inferenceChemicalName"],
                    "pubMedIds": row["pubMedIds"],
                    "taxonId": "9606",
                }
                payload_sha = hashlib.sha256(json.dumps(
                    payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")).hexdigest()
                record_objects.append(SourceRecord(
                    source_release=release,
                    source_record_id=record_id,
                    payload_sha256=payload_sha,
                    payload=payload,
                    status="accepted",
                ))
                relation_data.append((record_id, disease_entity.pk,
                    gene_entities[f"ncbi-gene:9606:{row['geneId']}"].pk, row))
        SourceRecord.objects.bulk_create(record_objects, batch_size=1000)
        records_by_id = {}
        relation_source_ids = [item[0] for item in relation_data]
        for start in range(0, len(relation_source_ids), 500):
            records_by_id.update(SourceRecord.objects.filter(
                source_release=release,
                source_record_id__in=relation_source_ids[start:start + 500],
            ).values_list("source_record_id", "pk"))

        relations = []
        for record_id, disease_pk, gene_pk, row in relation_data:
            relations.append(EvidenceRelation(
                source_release=release,
                source_record_id=record_id,
                source_record_ref_id=records_by_id[record_id],
                subject_id=disease_pk,
                object_id=gene_pk,
                relation_type="disease_target",
                evidence_type="ctd_curated_gene_disease",
                evidence_text=(row["directEvidence"] + ("; PubMed: " + "|".join(row["pubMedIds"])
                    if row["pubMedIds"] else ""))[:5000],
                organism="Homo sapiens",
                is_active=True,
                metadata={
                    "ctdDiseaseId": row["diseaseId"],
                    "ctdDiseaseName": row["sourceDiseaseName"],
                    "ctdDiseaseUrl": _disease_ctd_url(row["diseaseId"]),
                    "ncbiGeneId": row["geneId"],
                    "geneSymbol": row["sourceGeneSymbol"],
                    "ctdGeneUrl": _gene_ctd_url(row["geneId"]),
                    "taxonId": "9606",
                    "directEvidence": row["directEvidence"],
                    "curation": "manually_curated",
                    "inferenceChemicalName": row["inferenceChemicalName"],
                    "pubMedIds": row["pubMedIds"],
                    "sourceDataset": "CTD_curated_genes_diseases.tsv.gz",
                },
            ))
        EvidenceRelation.objects.bulk_create(relations, batch_size=1000)

        actual_records = SourceRecord.objects.filter(source_release=release).count()
        actual_relations = EvidenceRelation.objects.filter(source_release=release).count()
        actual_diseases = KnowledgeEntity.objects.filter(
            entity_type=KnowledgeEntity.EntityType.DISEASE,
            stable_id__in=[f"ctd-medic:{disease_id}" for disease_id in disease_ids],
        ).count()
        if actual_records != len(record_objects) or actual_relations != len(relations) or actual_diseases != len(disease_ids):
            raise ValueError(
                f"CTD publish count mismatch: records {actual_records}/{len(record_objects)}, "
                f"relations {actual_relations}/{len(relations)}, diseases {actual_diseases}/{len(disease_ids)}"
            )

        summary = {
            **snapshot["summary"],
            "diseaseEntities": actual_diseases,
            "targetEntities": len(gene_ids),
            "sourceRecords": actual_records,
            "diseaseTargetRelations": actual_relations,
            "diseaseNameMappings": len(disease_aliases),
        }
        release.metadata = {**metadata, "importState": "published", "importSummary": summary}
        release.published_at = timezone.now()
        release.save(update_fields=["metadata", "published_at"])
        source.last_success_at = timezone.now()
        source.save(update_fields=["last_success_at"])
    return {**summary, "releaseId": release.pk, "version": release.version, "applied": True}


class Command(BaseCommand):
    help = "Preview or import CTD curated human disease-target evidence; never imports inferred gene-disease rows."

    def add_arguments(self, parser):
        base = settings.BASE_DIR / "var" / "source-databases" / "CTD-2026-11-04"
        reference = settings.BASE_DIR / "var" / "target-reference"
        parser.add_argument("--associations", default=str(base / "CTD_curated_genes_diseases.tsv.gz"))
        parser.add_argument("--diseases", default=str(base / "CTD_diseases.obo.gz"))
        parser.add_argument("--gene-info", default=str(reference / "ncbi-gene-info-human-d332c8dcc76b.gz"))
        parser.add_argument("--apply", action="store_true", help="Publish this versioned CTD snapshot.")

    def handle(self, *args, **options):
        paths = [Path(options[key]).resolve() for key in ("associations", "diseases", "gene_info")]
        missing = [str(path) for path in paths if not path.is_file()]
        if missing:
            raise CommandError("Required public source file is missing: " + ", ".join(missing))
        try:
            snapshot = _load_snapshot(*paths)
            summary = {
                **snapshot["counts"],
                "releaseDate": snapshot["releaseDate"],
                "directEvidenceCounts": snapshot["directEvidenceCounts"],
                "files": {
                    path.name: {"sha256": digest, "bytes": size}
                    for path, digest, size in zip(paths,
                        (snapshot["associationSha256"], snapshot["diseaseSha256"], snapshot["geneInfoSha256"]),
                        (snapshot["associationBytes"], snapshot["diseaseBytes"], snapshot["geneInfoBytes"]))
                },
            }
            snapshot["summary"] = summary
            if options["apply"]:
                result = _publish(snapshot)
                result["sourceFiles"] = summary["files"]
            else:
                result = {**summary, "applied": False, "previewOnly": True}
        except (OSError, ValueError, KeyError, csv.Error) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
