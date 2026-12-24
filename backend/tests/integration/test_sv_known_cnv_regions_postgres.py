"""The known CNV regions an SV matches, loaded into and read from real Postgres.

The knowledgebase loader writes ClinGen's dosage scores and the recurrent mark of each region
(``reference_parsers``), and the SV page reads them back for its assembly
(``sv_known_cnv_regions.fetch_known_cnv_regions``): an assembly without a knowledgebase gives
no regions at all, not an empty list.

Synthetic regions on an assembly of their own, deleted afterwards. Skipped unless
``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import fresh_assembly, fresh_species, run_closing_stores

pytestmark = pytest.mark.integration

_KNOWLEDGEBASE = "\n".join(
    [
        "cnv_id\tsyndrome_name\tchromosome\tstart\tend\tcytoband\tsource\tsource_id\thi_score\tts_score",
        "kb1\tREGION_RECURRENT\tchr22\t1001\t5000\t22q11.21\tClinGen;ClinGen recurrent CNV\tISCA-1\t3\t1",
        "kb2\tREGION_TS\tchr22\t8001\t9000\t22q11.22\tClinGen\tISCA-2\t0\t3",
        # Two merged records whose haploinsufficiency scores disagree, and one ClinGen gives none.
        "kb3\tREGION_DISPUTED\tchr22\t20001\t21000\t22q11.23\tClinGen\tISCA-3;ISCA-4\t2;3\t",
    ]
)


def test_the_knowledgebase_scores_and_recurrent_regions_are_stored_and_read_for_the_sv_page() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.reference_parsers import REFERENCE_DATASET_LOADERS
    from backend.app.services.sv_known_cnv_regions import fetch_known_cnv_regions, known_cnv_region_overlaps

    async def _run():
        sessionmaker = get_postgres_sessionmaker()
        async with sessionmaker() as session:
            species = await fresh_species(session, f"sv-known-regions {uuid4()}")
            loaded = await fresh_assembly(session, species, f"sv-known-regions-{uuid4()}")
            empty = await fresh_assembly(session, species, f"sv-known-regions-empty-{uuid4()}")
            try:
                await REFERENCE_DATASET_LOADERS["clinical_cnvs"].load(session, loaded, _KNOWLEDGEBASE)
                await session.commit()
                regions = await fetch_known_cnv_regions(session, assembly_id=loaded)
                none = await fetch_known_cnv_regions(session, assembly_id=empty)
            finally:
                await session.execute(
                    text("DELETE FROM assemblies WHERE id IN (CAST(:a AS uuid), CAST(:b AS uuid))"),
                    {"a": loaded, "b": empty},
                )
                await session.execute(text("DELETE FROM species WHERE id = CAST(:s AS uuid)"), {"s": species})
                await session.commit()
        return regions, none

    regions, none = run_closing_stores(_run, init_schema=True)
    assert none is None
    assert sorted(
        (r.label, r.chr, r.start, r.end, r.recurrent, r.hi_score, r.ts_score) for r in regions or [] if not r.hi_disputed
    ) == [
        ("REGION_RECURRENT", "22", 1001, 5000, True, 3, 1),
        ("REGION_TS", "22", 8001, 9000, False, 0, 3),
    ]
    assert [(r.label, r.hi_score, r.ts_score, r.ts_disputed) for r in regions or [] if r.hi_disputed] == [
        ("REGION_DISPUTED", None, None, False)
    ]
    loss = known_cnv_region_overlaps(chrom="chr22", start=1, end=8500, change="loss", regions=regions)
    gain = known_cnv_region_overlaps(chrom="chr22", start=1, end=8500, change="gain", regions=regions)
    assert [(r.label, r.covered) for r in loss or []] == [("REGION_RECURRENT", 1.0)]
    assert [(r.label, r.covered) for r in gain or []] == [("REGION_RECURRENT", 1.0), ("REGION_TS", 0.5)]
