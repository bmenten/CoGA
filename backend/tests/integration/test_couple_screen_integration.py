"""The *Carrier couple* page of a carrier screen, on real Postgres and ClickHouse (``couple_screen``).

A couple whose findings lie in different data types and go by different gene names, stored as an import
stores them. One gene per case:

- NEWNAME: the woman's small variant, annotated by the gene's earlier symbol, and the man's deletion,
  read by its present one: one gene, at risk;
- RENAMED: a variant of both, in a gene the panel lists by its earlier symbol while HGNC and the
  annotation give the present one: to assess;
- ONLYHERS: a finding of hers alone, in a gene read in him but for the depth nobody delivered;
- OFFPANEL: his class 5 deletion of a gene the panel does not list, for which the caller named no gene;
- GENEX, on the X chromosome: the man's deletion alone, his one copy of the gene;
- SMN1: one copy in both, by Paraphase, on no panel list and still read;
- FMR1: the man's premutation, the woman's file without a call there.

The page names the panel version, records its use, and says what was not read. A family outside the
caller's projects answers as an unknown one; without the panel the page refuses. A sign-out freezes the
same screen, and keeps the locks of its transaction while it reads it.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.tests.integration._datastores import (
    TRGT_VCF_HEADER,
    admin_account,
    drop_assembly_tables,
    run_closing_stores,
    small_variant,
    trgt_family,
    vep_annotations,
    write_small_variants,
)
from backend.tests.integration._gene_names import forget_gene_names, hgnc_set, store_gene_names
from backend.tests.integration._signed_analyses import fresh_project

pytestmark = pytest.mark.integration

_CSQ = "Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|BIOTYPE"
# Each partner's one repeat call: a normal HTT in hers, an FMR1 premutation in his.
_REPEATS = {
    "WOMAN": "chr4\t3074876\t.\tN\t<TR>\t.\t.\tTRID=HD_HTT;END=3074933;MOTIFS=CAG;STRUC=<TR>\tGT:AL:MC\t1/2:57,69:19,23\n",
    "MAN": "chrX\t147912049\t.\tN\t<TR>\t.\t.\tTRID=FXS_FMR1;END=147912111;MOTIFS=CGG;STRUC=<TR>\tGT:AL:MC\t1/1:180,180:60,60\n",
}
# A gene of the panel without a protein: no SV is read in it, and the page says so.
_RNA_GENE = "RNAGENE"
# Every gene has two exons, over which the couple's deletions run.
_GENES = {
    "NEWNAME": ("1", 1_000_000),
    "ONLYHERS": ("1", 2_000_000),
    "GENEX": ("X", 40_000_000),
    "RENAMED": ("1", 4_000_000),
    "OFFPANEL": ("1", 5_000_000),
}
_PANEL = ["EARLIER", "GENEX", "NEWNAME", "ONLYHERS", _RNA_GENE]
# HGNC's rows of them (``_gene_names``). Two genes went by TWICE before, and ONLYHERS is a gene of its own
# now: neither joins anything.
_HGNC_ROWS = [
    (f"HGNC:{number}", symbol, "synthetic gene", "Approved", "", former, "")
    for number, (symbol, former) in enumerate(
        {"NEWNAME": "OLDNAME|TWICE|ONLYHERS", "ONLYHERS": "", "GENEX": "TWICE", "RENAMED": "EARLIER"}.items(), 910001
    )
]


def _small(gene: str, position: int, sample: str) -> Any:
    annotations = vep_annotations(_CSQ, [f"T|stop_gained|HIGH|{gene}||Transcript|TX-{gene}|protein_coding"])
    record = small_variant(f"1-{position}-C-T", annotations, sample=sample)
    return replace(record, gene_symbols=[gene])


def _deletion(gene: str, sample: str, gt: str) -> Any:
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    chrom, start = _GENES[gene]
    return StructuralVariantRecord(
        variant_key=None, variant_id=f"{chrom}-{start}-{start + 5_000}-DEL", chr=chrom, start=start,
        end=start + 5_000, sv_type="DEL", source="sawfish", remote_chr=None, remote_start=None, remote_end=None,
        sv_len=-5_000, filters=["PASS"], gene_symbols=[], annotations=[{"info": {}}],
        calls=[StructuralVariantCall(sample=sample, gt=gt, qual=None, read_support=12, filter="PASS")],
    )


async def _gene_reference(session: Any, assembly_id: str, tag: str) -> None:
    for gene, (chrom, start) in {**_GENES, _RNA_GENE: ("1", 3_000_000)}.items():
        exons = [
            {"name": f"exon{number}", "start": start + 1_000 * number, "end": start + 1_000 * number + 100}
            for number in (1, 2)
        ]
        await session.execute(
            text(
                'INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, "end", exons, strand, biotype, '
                "description, source, extra) VALUES (CAST(:a AS uuid), :id, :gene, :chr, :start, :end, "
                "CAST(:exons AS jsonb), 1, 'protein_coding', '', 'test', CAST(:extra AS jsonb))"
            ),
            {
                "a": assembly_id, "id": f"TX-{gene}-{tag}", "gene": gene, "chr": chrom, "start": start,
                "end": start + 3_000, "exons": json.dumps(exons), "extra": json.dumps({"gene_type": "lncRNA" if gene == _RNA_GENE else "protein_coding"}),
            },
        )
    await session.execute(
        text(
            "INSERT INTO reference_dataset_imports (assembly_id, dataset_type, inserted, performed_at) "
            "VALUES (CAST(:a AS uuid), 'genes', :n, clock_timestamp())"
        ),
        {"a": assembly_id, "n": len(_GENES) + 1},
    )


async def _exercise() -> dict[str, Any]:
    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas import GenePanelCreate, SmallVariantReviewUpdate, StructuralVariantReviewUpdate
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_structural_variant_records,
    )
    from backend.app.services.couple_screen import couple_screen_record, family_couple_screen
    from backend.app.services.family_metadata_context import build_family_metadata_context
    from backend.app.services.family_package_variants import _replace_sample_paraphase_rows
    from backend.app.services.panel_metadata_service import create_panel_data
    from backend.app.services.panel_use_audit import applied_gene_panels
    from backend.app.services.repeat_expansion_pg import ingest_trgt_text, seed_builtin_repeat_catalog
    from backend.app.services.requested_panels import CARRIER_PANEL
    from backend.app.services.signout_scope import signout_scope
    from backend.app.services.small_variant_review_pg import upsert_small_variant_review
    from backend.app.services.structural_variant_review_pg import upsert_structural_variant_review

    await init_clickhouse_schema()
    tag = uuid4().hex[:8].upper()
    # A name whose pseudo-autosomal regions CoGA knows.
    assembly, label = f"GRCh38.p{int(tag, 16)}", f"COUPLE-{tag}"
    woman, man = f"{label}-WOMAN", f"{label}-MAN"
    out: dict[str, Any] = {"woman": woman, "man": man}
    async with get_postgres_sessionmaker()() as session:
        await seed_builtin_repeat_catalog(session)
        project, assembly_id, _species = await fresh_project(session, f"project {tag}", assembly)
        family, contexts = await trgt_family(session, label, {"WOMAN": "female", "MAN": "male"})
        contexts = {
            name: replace(context, assembly_id=assembly_id, assembly_name=assembly) for name, context in contexts.items()
        }
        await session.execute(
            text("UPDATE families SET metadata = CAST(:m AS jsonb) WHERE id = CAST(:f AS uuid)"),
            {"f": family, "m": json.dumps({"analyses": ["expanded_carrier_screening"]})},
        )
        await session.execute(
            text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
            {"f": family, "p": project},
        )
        await session.execute(
            text(
                "INSERT INTO family_members (family_id, sample_id, role) "
                "SELECT family_id, id, CASE sex WHEN 'female' THEN 'mother' ELSE 'father' END "
                "FROM samples WHERE family_id = CAST(:f AS uuid)"
            ),
            {"f": family},
        )
        await session.execute(
            text(
                "INSERT INTO family_relationships (family_id, relationship_type, sample_id_a, sample_id_b) "
                "VALUES (CAST(:f AS uuid), 'couple', CAST(:a AS uuid), CAST(:b AS uuid))"
            ),
            {"f": family, "a": contexts["WOMAN"].sample_uuid, "b": contexts["MAN"].sample_uuid},
        )
        user = await admin_account(session, f"admin-{tag}")
        await _gene_reference(session, assembly_id, tag)
        await session.commit()

        await ensure_clickhouse_variant_tables(assembly)
        hers = [_small("OLDNAME", 1_001_050, woman), _small("ONLYHERS", 2_001_050, woman)]
        of_both = _small("RENAMED", 4_001_050, woman)
        svs = [_deletion("NEWNAME", man, "0/1"), _deletion("GENEX", man, "1/1"), _deletion("OFFPANEL", man, "0/1")]
        # His reference genotype at her variants, as a joint callset holds it.
        his = {"sample": man, "gt": "0/0", "af": [0.0], "ad": [30, 0]}
        await write_small_variants(
            assembly, family, [project],
            [
                *(replace(record, calls=[*record.calls, replace(record.calls[0], **his)]) for record in hers),
                replace(of_both, calls=[*of_both.calls, replace(of_both.calls[0], sample=man)]),
            ],
        )
        await insert_structural_variant_records(assembly, family, [project], svs)
        for name, context in contexts.items():
            await _replace_sample_paraphase_rows(session, sample_context=context, rows=[_one_copy_of_smn1(context)])
            await ingest_trgt_text(
                session, sample_context=context,
                text_value=TRGT_VCF_HEADER.format(column=context.sample_id) + _REPEATS[name],
                metadata={"source": "trgt", "filename": f"{name}.vcf"},
            )

        async def page(reader: Any = user) -> Any:
            context = await build_family_metadata_context(
                session, family_identifier=label, user=reader, analysis="expanded_carrier_screening"
            )
            return await family_couple_screen(session, context, user=reader)

        try:
            with pytest.raises(HTTPException) as refused:
                await page()
            out["without_panel"] = (refused.value.status_code, refused.value.detail)
            await create_panel_data(session, GenePanelCreate(name=CARRIER_PANEL, genes=_PANEL), user)
            # After the panel: a gene renamed since keeps in it the symbol it was saved with.
            await store_gene_names(hgnc_set(_HGNC_ROWS))
            context = await build_family_metadata_context(session, family_identifier=label, user=user)
            for record in hers:
                await upsert_small_variant_review(
                    session, context=context, variant_id=record.variant_id, user=user,
                    payload=SmallVariantReviewUpdate(tags=["acmg_class_5"], classification="Pathogenic - class 5"),
                )
            out["before_the_sv_review"] = await page()
            for record in svs:
                await upsert_structural_variant_review(
                    session, context=context, variant_id=record.variant_id, user=user,
                    payload=StructuralVariantReviewUpdate(tags=["acmg_class_5"], classification="Pathogenic - class 5"),
                )
            out["page"] = await page()
            out["applied"] = await applied_gene_panels(session, context)
            async with get_postgres_sessionmaker()() as signing, get_postgres_sessionmaker()() as another:
                await signing.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": label})
                # The SV index is out of date, so the record's read builds it.
                await signing.execute(
                    text("DELETE FROM family_sv_gene_index_status WHERE family_id = CAST(:f AS uuid)"), {"f": family}
                )
                async with signing.begin_nested():
                    signed_as = await build_family_metadata_context(
                        signing, family_identifier=label, user=user, analysis="expanded_carrier_screening"
                    )
                    out["record"] = await couple_screen_record(
                        signing, signed_as, signout_scope(signed_as.family_metadata, "expanded_carrier_screening")
                    )
                out["lock_let_go"] = (
                    await another.execute(text("SELECT pg_try_advisory_xact_lock(hashtext(:k))"), {"k": label})
                ).scalar_one()
            with pytest.raises(HTTPException) as hidden:
                await page(user.model_copy(update={"role": "viewer"}))
            out["outside_the_projects"] = hidden.value.status_code
        finally:
            await session.rollback()
            await session.execute(text("DELETE FROM gene_panels WHERE name = :n"), {"n": CARRIER_PANEL})
            await session.commit()
            await forget_gene_names()
            await drop_assembly_tables(assembly)
    return out


def _one_copy_of_smn1(context: Any) -> dict[str, Any]:
    """The row an import makes of the *SMN1* region of a sample's Paraphase file."""
    payload = {"smn1_cn": 1, "smn2_cn": 2, "phase_region": "38:chr5:70917100-70961220"}
    return {
        "sample_id": context.sample_uuid, "family_id": context.family_uuid, "assembly_id": context.assembly_id,
        "gene_symbol": "smn1", "total_cn": None, "gene_cn": None, "highest_total_cn": None, "sample_sex": None,
        "phase_region": payload["phase_region"], "region_depth_json": "{}", "genome_depth": None,
        "payload_json": json.dumps(payload), "metadata_json": "{}",
    }


@pytest.fixture(scope="module")
def run() -> dict[str, Any]:
    return run_closing_stores(_exercise, init_schema=True)


def _findings(genes: list[Any]) -> dict[str, tuple[bool, list[list[tuple[str, str]]]]]:
    return {
        gene.gene: (
            gene.on_panel,
            [[(finding.kind, finding.weight) for finding in partner.findings] for partner in gene.partners],
        )
        for gene in genes
    }


def _hers_first(screen: Any, run: dict[str, Any], genes: list[Any]) -> dict[str, Any]:
    order = [partner.samples[0] for partner in screen.partners]
    assert sorted(order) == sorted([run["woman"], run["man"]])
    found = _findings(genes)
    return found if order[0] == run["woman"] else {gene: (on, partners[::-1]) for gene, (on, partners) in found.items()}


def test_the_findings_of_every_data_type_meet_in_one_gene(run: dict[str, Any]) -> None:
    screen = run["page"]
    assert _hers_first(screen, run, screen.at_risk) == {
        "FMR1": (False, [[], [("repeat", "known")]]),
        "GENEX": (True, [[], [("structural_variant", "known")]]),
        "NEWNAME": (True, [[("small_variant", "known")], [("structural_variant", "known")]]),
        "SMN1": (False, [[("paraphase", "known")], [("paraphase", "known")]]),
    }


def test_a_finding_of_one_partner_is_to_assess_where_the_other_was_not_fully_read(run: dict[str, Any]) -> None:
    screen = run["page"]
    [_uncertain, gene] = screen.to_assess
    assert gene.gene == "ONLYHERS"
    not_read = {
        partner.samples[0]: reading.not_read for partner, reading in zip(screen.partners, gene.partners, strict=True)
    }
    # Only he has an SV file.
    assert not_read == {
        run["woman"]: ["SVs not loaded", "depth per gene not loaded"],
        run["man"]: ["depth per gene not loaded"],
    }


def test_a_small_variant_is_read_by_the_present_name_of_a_gene_the_panel_lists_by_an_earlier_one(
    run: dict[str, Any],
) -> None:
    screen = run["page"]
    [renamed, _one_partner] = screen.to_assess
    assert _findings([renamed]) == {"EARLIER": (True, [[("small_variant", "uncertain")]] * 2)}


def test_a_classed_deletion_off_the_panel_is_shown_apart_though_its_caller_named_no_gene(run: dict[str, Any]) -> None:
    screen = run["page"]
    assert _hers_first(screen, run, screen.unmatched) == {
        "OFFPANEL": (False, [[], [("structural_variant", "known")]]),
    }
    [gene] = screen.unmatched
    assert {gap for partner in gene.partners for gap in partner.not_read} == {
        "not a gene of the panel, so not read as a whole"
    }


def test_an_unreviewed_deletion_is_to_assess(run: dict[str, Any]) -> None:
    before = run["before_the_sv_review"]
    assert {"GENEX", "NEWNAME"} <= set(_findings(before.to_assess))
    assert list(_findings(before.at_risk)) == ["FMR1", "SMN1"]


def test_the_page_opens_with_what_was_not_read(run: dict[str, Any]) -> None:
    said = run["page"].not_read
    assert f"{run['man']}: no depth per gene loaded." in said
    # Her repeat file holds no call of FMR1. The assembly holds no transcript of the genes always read, and
    # one of the panel's genes codes for no protein: no SV is ever read there.
    assert any(sentence.startswith(f"{run['woman']}: no repeat result for ") and "FMR1" in sentence for sentence in said)
    assert "No SV was read in CYP21A2, DMD, FMR1, RNAGENE, SMN1: the assembly holds no coding transcript there." in said


def test_the_panel_version_is_named_and_its_use_recorded(run: dict[str, Any]) -> None:
    panel = run["page"].panel
    assert (panel.name, panel.version, panel.gene_count) == ("BeGECS v3", 1, len(_PANEL))
    assert [(used["name"], used["version"]) for used in run["applied"]] == [("BeGECS v3", 1)]


def test_a_sign_out_freezes_the_page_and_keeps_its_locks(run: dict[str, Any]) -> None:
    assert run["record"] == run["page"]
    assert run["lock_let_go"] is False


def test_the_page_refuses_without_the_panel_and_for_a_family_the_caller_cannot_see(run: dict[str, Any]) -> None:
    assert run["without_panel"] == (
        409,
        "No gene panel was requested for this carrier screen, and BeGECS v3 is not in CoGA, so the couple was not read.",
    )
    assert run["outside_the_projects"] == 404
