"""A conventional NIPT's findings named from real Postgres (``cnipt_finding_names``): the bands of
the assembly's chromosomes, its protein-coding genes with ClinGen's dosage scores, and its
clinical CNV knowledgebase; and an assembly that holds none of them.

Synthetic references on an assembly of their own, deleted afterwards. Skipped unless
``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import fresh_assembly, fresh_species, run_closing_stores

pytestmark = pytest.mark.integration

_BANDS = [
    {"name": "q11", "start": 0, "end": 5_000_000, "stain": "gneg"},
    {"name": "q12", "start": 5_000_000, "end": 9_000_000, "stain": "gpos50"},
]
# A gene ClinGen's download failed for: the reference holds dbNSFP's copy of its score alone.
_UNREAD = "CNIPTGENEU"
# (gene, its start, its type, ClinGen's haploinsufficiency and triplosensitivity scores)
_GENES = [
    ("CNIPTGENEA", 1_000_000, "protein_coding", "3", "0"),
    (_UNREAD, 2_000_000, "protein_coding", "3", None),
    ("CNIPTGENEB", 4_000_000, "protein_coding", "30", "3"),
    ("CNIPTLNC", 4_200_000, "lncRNA", "3", "3"),
    ("CNIPTGENEC", 8_000_000, "protein_coding", "3", "3"),
]
_KNOWLEDGEBASE = "\n".join(
    [
        "cnv_id\tsyndrome_name\tchromosome\tstart\tend\tcytoband\tsource\tsource_id\thi_score\tts_score",
        "kb1\tREGION_RECURRENT\tchr22\t1000001\t3000000\t22q11\tClinGen;ClinGen recurrent CNV\tISCA-1\t3\t1",
        "kb2\tREGION_TS\tchr22\t4000001\t8000000\t22q12\tClinGen\tISCA-2\t0\t3",
    ]
)


async def _seed(session: Any, assembly: str) -> None:
    from backend.app.services.reference_parsers import REFERENCE_DATASET_LOADERS

    await session.execute(
        text(
            "INSERT INTO chromosomes (assembly_id, chr, size, bands) "
            "VALUES (CAST(:a AS uuid), '22', 9000000, CAST(:bands AS jsonb))"
        ),
        {"a": assembly, "bands": json.dumps(_BANDS)},
    )
    for gene, start, gene_type, hi, ts in _GENES:
        await session.execute(
            text(
                """
                INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, "end", exons, strand,
                                   biotype, description, source, extra)
                VALUES (CAST(:a AS uuid), :transcript, :gene, '22', :start, :end, CAST(:exons AS jsonb),
                        1, 'protein_coding', '', 'test', CAST(:extra AS jsonb))
                """
            ),
            {
                "a": assembly,
                "transcript": f"TX-{gene}",
                "gene": gene,
                "start": start,
                "end": start + 1_000,
                "exons": json.dumps([{"name": "exon1", "start": start, "end": start + 1_000}]),
                "extra": json.dumps({"gene_type": gene_type}),
            },
        )
        await session.execute(
            text(
                "INSERT INTO gene_info (assembly_id, hgnc_symbol, extra, source_status) "
                "VALUES (CAST(:a AS uuid), :gene, CAST(:e AS jsonb), CAST(:status AS jsonb))"
            ),
            {
                "a": assembly,
                "gene": gene,
                "status": json.dumps(
                    {"clingen_dosage": {"status": "error"}}
                    if gene == _UNREAD
                    else {
                        "clingen_dosage": {
                            "status": "success",
                            "release": "2026-12-01",
                            "release_detail": {"checksum": "sha-1"},
                        }
                    }
                ),
                "e": json.dumps(
                    {
                        "clingen_dosage_assertions": [
                            {"haploinsufficiency": hi, "description": "Sufficient evidence"}
                            if gene == _UNREAD
                            else {"hgnc_id": "HGNC:1", "haploinsufficiency": hi, "triplosensitivity": ts}
                        ]
                    }
                ),
            },
        )
    await REFERENCE_DATASET_LOADERS["clinical_cnvs"].load(session, assembly, _KNOWLEDGEBASE)
    await session.commit()


def test_findings_are_named_from_the_assemblys_own_references() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.cnipt_finding_names import named_cnipt_findings
    from backend.app.services.reference_parsers import REFERENCE_DATASET_LOADERS

    findings = [
        {"chrom": "22", "start": 0, "end": 4_500_000, "kind": "segmental", "direction": "loss"},
        {"chrom": "22", "start": 3_000_000, "end": 6_000_000, "kind": "segmental", "direction": "gain"},
        {"chrom": "22", "start": 0, "end": 9_000_000, "kind": "chromosome", "direction": "gain"},
    ]

    async def _run() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        async with get_postgres_sessionmaker()() as session:
            species = await fresh_species(session, f"cnipt-names {uuid4()}")
            loaded = await fresh_assembly(session, species, f"cnipt-names-{uuid4()}")
            empty = await fresh_assembly(session, species, f"cnipt-names-empty-{uuid4()}")
            try:
                await _seed(session, loaded)
                named = await named_cnipt_findings(session, assembly_id=loaded, findings=findings)
                # A reload of the same knowledgebase names every finding as before, region IDs included.
                loader = REFERENCE_DATASET_LOADERS["clinical_cnvs"]
                await session.execute(text(loader.delete_sql), {"assembly_id": loaded})
                await loader.load(session, loaded, _KNOWLEDGEBASE)
                assert await named_cnipt_findings(session, assembly_id=loaded, findings=findings) == named
                unnamed = await named_cnipt_findings(session, assembly_id=empty, findings=findings)
            finally:
                await session.rollback()
                await session.execute(
                    text("DELETE FROM assemblies WHERE id IN (CAST(:a AS uuid), CAST(:b AS uuid))"),
                    {"a": loaded, "b": empty},
                )
                await session.execute(text("DELETE FROM species WHERE id = CAST(:s AS uuid)"), {"s": species})
                await session.commit()
        return named, unnamed

    (loss, gain, trisomy), unnamed = run_closing_stores(_run, init_schema=True)

    # The non-coding gene is not counted, and each change reads its own ClinGen score.
    assert (loss["cytoband"], loss["genes"].count, loss["genes"].dosage_sensitive) == ("22q11", 3, ["CNIPTGENEA"])
    assert (gain["cytoband"], gain["genes"].count, gain["genes"].dosage_sensitive) == ("22q11-22q12", 1, ["CNIPTGENEB"])
    # Which release of ClinGen's file was read, and for how many genes none was.
    assert (loss["genes"].dosage_unread, [release.release for release in loss["genes"].dosage_releases]) == (
        1,
        ["2026-12-01"],
    )
    assert (gain["genes"].dosage_unread, len(gain["genes"].dosage_releases)) == (0, 1)
    assert [(region.label, region.covered) for region in loss["known_cnv_regions"]] == [("REGION_RECURRENT", 1.0)]
    assert [(region.label, region.covered) for region in gain["known_cnv_regions"]] == [("REGION_TS", 0.5)]
    assert (trisomy["cytoband"], trisomy["genes"], trisomy["known_cnv_regions"]) == ("22q11-22q12", None, None)
    assert {(finding["cytoband"], finding["genes"], finding["known_cnv_regions"]) for finding in unnamed} == {
        (None, None, None)
    }
