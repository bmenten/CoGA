"""The small-variant de novo rule (REQ-DIAG-002) on the cases the ACMG evaluator reads too.

``frontend/src/lib/__tests__/fixtures/deNovoCases.json`` holds each case once: its family (members,
parent-child links with the role each link gives, same-individual links), the record's calls and
what the ranking's de novo flag says of it (``ranking_de_novo``). The case is read here through the
ranking itself (``_segregation_modes_by_variant``), so the links, people and roles are those the
family's context gives; ``deNovoCases.test.ts`` reads the same cases through PS2/PM6.

Every case is also read with its members, links and calls in reverse order: the flag does not
depend on the order the pedigree or the callset lists them in.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from backend.app.services.clickhouse_variant_queries import _segregation_modes_by_variant
from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.sex_chromosomes import hemizygous_chromosome
from backend.app.services.variant_prioritization import MODE_DE_NOVO
from backend.tests._second_hit_fakes import NO_SVS
from backend.tests._segregation_flags import flag, members_of

_CASES_PATH = (
    Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "__tests__" / "fixtures" / "deNovoCases.json"
)
CASES: list[dict[str, Any]] = json.loads(_CASES_PATH.read_text(encoding="utf-8"))["cases"]


def _context(case: dict[str, Any], *, reverse: bool) -> FamilyMetadataContext:
    def order(items: list[Any]) -> list[Any]:
        return list(reversed(items)) if reverse else list(items)

    members = order(case["members"])
    links = [
        {
            "relationship_type": "parent_child",
            "sample_id_a": parent,
            "role_a": role,
            "sample_id_b": child,
            "role_b": "child",
        }
        for parent, child, role in case["parent_child"]
    ] + [
        {
            "relationship_type": "same_individual",
            "sample_id_a": second if reverse else first,
            "sample_id_b": first if reverse else second,
        }
        for first, second in case["same_individual"]
    ]
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM",
        project_ids=["project-uuid"],
        sample_rows=[
            {"sample_id": sample, "sex": sex, "clinical_status": status, "role": role}
            for sample, sex, status, role in members
        ],
        sample_uuid_to_name={},
        sample_name_to_uuid={sample: f"u-{sample}" for sample, *_rest in members},
        affected_sample_names=[sample for sample, _sex, status, _role in members if status == "affected"],
        relationship_rows=order(links),
        assembly_id="assembly-uuid",
        assembly_name=case["assembly"],
    )


def _record(case: dict[str, Any], *, reverse: bool) -> SmallVariantRecord:
    calls = [
        SmallVariantCall(sample=sample, gt=gt, gq=99, dp=dp, af=[], ad=[], ps=None)
        for sample, (gt, dp) in case["calls"].items()
    ]
    return SmallVariantRecord(
        variant_key=1,
        variant_id=case["id"],
        chr=case["chrom"],
        start=case["pos"],
        end=case["pos"],
        ref="A",
        alt="G",
        source=None,
        rsid=None,
        filters=[],
        gene_symbols=["GENE1"],
        annotations=[],
        calls=list(reversed(calls)) if reverse else calls,
    )


def _ranking_de_novo(case: dict[str, Any], *, reverse: bool = False) -> bool:
    context = _context(case, reverse=reverse)
    record = _record(case, reverse=reverse)
    modes = _segregation_modes_by_variant(
        flag([record], **members_of(context)), context=context, second_hits=NO_SVS
    )
    return MODE_DE_NOVO in modes[record.variant_id]


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_the_ranking_flags_de_novo_as_the_case_says(case: dict[str, Any]) -> None:
    assert _ranking_de_novo(case) is case["ranking_de_novo"]


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_the_flag_does_not_depend_on_the_order_of_members_links_or_calls(case: dict[str, Any]) -> None:
    assert _ranking_de_novo(case, reverse=True) is case["ranking_de_novo"]


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_the_case_states_where_a_male_is_hemizygous_as_the_backend_does(case: dict[str, Any]) -> None:
    # The frontend reads hemizygous_in_males from the backend; the case must say what it serves.
    served = hemizygous_chromosome(case["assembly"], case["chrom"], case["pos"]) is not None
    assert served is case["hemizygous_in_males"]
