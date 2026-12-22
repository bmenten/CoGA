"""A PGT family whose mother was sampled twice, from the phased file to the embryo calls: the
blocks (``HaplotypeBlockBuilder``), their colours (``annotate_lineage``) and the phased markers
the QC gates count (``phased_marker_service``) read the one of her samples the file holds, and
every child of hers in the file, whichever of her samples it is recorded under. With both her
samples in the file one is read, and the other is no relative of hers.

Only the stores are stubbed (``_pgt_haplotype_pipeline``). Synthetic IDs and genotypes only.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

import pytest

from backend.app.schemas.pgt import PgtEmbryoOut, PgtIndicationOut
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests._pgt_haplotype_pipeline import Genotypes, analysed_indication, stored_blocks

MB = 1_000_000
ROI = {"roi_query": "GENE1", "roi_label": "GENE1", "roi_source": "gene", "roi_chr": "1", "roi_start": 30_500_000,
       "roi_end": 30_600_000}


@dataclass(frozen=True)
class Child:
    """A child of the couple in the file: the father's homolog it carries (the other one from
    ``crossover`` on) and the mother's (the other one from ``maternal_crossover`` on). The builder
    labels the affected index's homologs 1."""

    paternal: int
    maternal: int
    crossover: int | None = None
    maternal_crossover: int | None = None
    # Both of the father's homologs, as in a trisomy: imputation forced into two copies reads
    # either of them at each site.
    both_paternal: bool = False

    def paternal_at(self, pos: int) -> int:
        return 1 - self.paternal if self.crossover is not None and pos >= self.crossover else self.paternal

    def maternal_at(self, pos: int) -> int:
        crossed = self.maternal_crossover is not None and pos >= self.maternal_crossover
        return 1 - self.maternal if crossed else self.maternal


# The mother's first sample (MOTHER) is named by the index and the first cycle's embryos (E1, E2);
# the file holds her second one (MOTHER2), named by the second cycle's (E3, E4).
MOTHER_OF = {"INDEX": "MOTHER", "E1": "MOTHER", "E2": "MOTHER", "E3": "MOTHER2", "E4": "MOTHER2"}
# The father and the index share his homolog 1: the dominant haplotype, which E3 carries and E4
# does not.
CARRIED = {"INDEX": Child(1, 1), "E3": Child(1, 0), "E4": Child(0, 1)}


def _context(affected: tuple[str, ...] = ("FATHER",), mother_of: dict[str, str] = MOTHER_OF) -> FamilyMetadataContext:
    """The family, the parent (as its samples ``affected``) and the index affected, each child
    recorded under a sample of its mother (``mother_of``), and her father under her first one."""
    roles = {"FATHER": "father", "MOTHER": "mother", "MOTHER2": "mother", "GRANDFATHER": "father", "INDEX": "proband"} | {
        name: "embryo" for name in mother_of if name != "INDEX"
    }

    def parent(name: str, child: str) -> dict[str, Any]:
        return {"relationship_type": "parent_child", "sample_id_a": name, "sample_id_b": child, "role_a": roles[name]}

    return FamilyMetadataContext(
        family_uuid="11111111-1111-1111-1111-111111111111",
        family_id="FAM_PGT",
        project_ids=["p1"],
        sample_rows=[
            {"sample_id": name, "role": role, "sex": {"father": "male", "mother": "female"}.get(role, "und"),
             "clinical_status": "affected" if name in (*affected, "INDEX") else "unknown",
             "carrier_status": "unknown", "carrier_type": None}
            for name, role in roles.items()
        ],
        sample_uuid_to_name={f"u-{name}": name for name in roles},
        sample_name_to_uuid={name: f"u-{name}" for name in roles},
        affected_sample_names=[*affected, "INDEX"],
        assembly_id="a1",
        assembly_name="GRCh38",
        relationship_rows=[
            *(parent("FATHER", child) for child in mother_of),
            *(parent(mother, child) for child, mother in mother_of.items()),
            parent("GRANDFATHER", "MOTHER"),
            {"relationship_type": "same_individual", "sample_id_a": "MOTHER", "sample_id_b": "MOTHER2"},
        ],
    )


def _analysis(
    monkeypatch: pytest.MonkeyPatch,
    children: dict[str, Child],
    *,
    context: FamilyMetadataContext | None = None,
    her_samples: tuple[str, ...] = ("MOTHER2",),
    grandfather: bool = False,
    spacing: int = 5_000,
    maternal_first: bool = False,
) -> PgtIndicationOut:
    """The family's analysis at its indication, from a phased file of 60 Mb of chromosome 1, a
    site every ``spacing``, that holds the father, ``her_samples`` of the mother, her father (who
    gave her homolog 0) with ``grandfather``, and ``children``. A child's two alleles stand in
    either order in a phased file: ``maternal_first`` writes the mother's first."""
    rng = random.Random(7)
    names = ["FATHER", *her_samples, *(["GRANDFATHER"] if grandfather else []), *children]
    genotypes: Genotypes = []
    for pos in range(5_000, 60 * MB, spacing):
        father, mother = ((rng.randint(0, 1), rng.randint(0, 1)) for _ in range(2))
        calls = [f"{father[0]}|{father[1]}", *(f"{mother[0]}|{mother[1]}" for _ in her_samples)]
        if grandfather:
            calls.append(f"{mother[0]}|{rng.randint(0, 1)}")
        for child in children.values():
            paternal = father[rng.randint(0, 1) if child.both_paternal else child.paternal_at(pos)]
            alleles = paternal, mother[child.maternal_at(pos)]
            calls.append("|".join(map(str, reversed(alleles) if maternal_first else alleles)))
        genotypes.append((pos, names, calls))
    context = context or _context()
    blocks = stored_blocks(context, genotypes, chrom="1", chrom_size=60 * MB)
    return analysed_indication(monkeypatch, context, genotypes, blocks, model="AD", roi=ROI)


def _embryo(indication: PgtIndicationOut, name: str) -> PgtEmbryoOut:
    return next(embryo for embryo in indication.embryos if embryo.sample == name)


@pytest.mark.parametrize("maternal_first", [False, True])
def test_the_embryos_the_file_holds_are_called_with_their_markers_counted(monkeypatch, maternal_first: bool) -> None:
    indication = _analysis(monkeypatch, CARRIED, maternal_first=maternal_first)

    assert [(h.origin, h.homolog) for h in indication.disease_haplotypes] == [("paternal", "1")]
    assert indication.gated_members == []
    called = {name: _embryo(indication, name) for name in ("E3", "E4")}
    assert {name: embryo.call for name, embryo in called.items()} == {
        "E3": "affected_or_at_risk",
        "E4": "unaffected_non_carrier",
    }
    for name, embryo in called.items():
        # Counted against the father and her second sample, and passing on both flanks.
        assert embryo.qc is not None and embryo.qc_verdict is not None
        assert embryo.qc.paternal_markers >= 20 and embryo.qc.maternal_markers >= 20
        assert embryo.qc_verdict.status == "pass"
        # Her blocks colour theirs: both homologs each carries are read.
        assert {h.origin: int(h.homolog) for h in embryo.inherited} == {
            "paternal": CARRIED[name].paternal,
            "maternal": CARRIED[name].maternal,
        }
    # The first cycle's embryos are not in this file: missing data, not a call.
    assert {(_embryo(indication, name).call, _embryo(indication, name).roi_not_covered) for name in ("E1", "E2")} == {
        ("uninformative", True)
    }


@pytest.mark.parametrize("maternal_first", [False, True])
def test_an_embryo_recorded_under_her_other_sample_is_called_from_its_own_blocks(
    monkeypatch, maternal_first: bool
) -> None:
    # E1 crosses over to the father's homolog 1, the dominant haplotype, 300 kb before the ROI, in
    # a file with few sites: its own markers and blocks show it, whichever sample of its mother it
    # is recorded under. E2 carries his homolog 0 throughout.
    indication = _analysis(
        monkeypatch,
        {**CARRIED, "E1": Child(0, 1, crossover=30_200_000), "E2": Child(0, 0)},
        spacing=9_000,
        maternal_first=maternal_first,
    )

    first_cycle = {name: _embryo(indication, name) for name in ("E1", "E2")}
    assert {name: embryo.call for name, embryo in first_cycle.items()} == {
        "E1": "affected_or_at_risk",
        "E2": "unaffected_non_carrier",
    }
    for embryo in first_cycle.values():
        assert embryo.qc is not None and embryo.qc.paternal_block_markers >= 20
        assert (embryo.markers_off_block, embryo.qc.paternal_block_discordance) == ([], 0.0)
        # Her side is read too, against her sample in the file.
        assert {h.origin for h in embryo.inherited} == {"paternal", "maternal"}


def test_an_embryo_carrying_both_of_the_father_s_homologs_is_not_called(monkeypatch) -> None:
    embryo = _embryo(_analysis(monkeypatch, {**CARRIED, "E3": Child(1, 0, both_paternal=True)}), "E3")

    assert (embryo.call, embryo.mixed_homologs) == ("uninformative", ["paternal"])


def test_an_index_carrying_both_of_the_father_s_homologs_withholds_the_disease_haplotype(monkeypatch) -> None:
    indication = _analysis(monkeypatch, {**CARRIED, "INDEX": Child(1, 1, both_paternal=True)})

    assert [(gated.sample, gated.mixed_homologs) for gated in indication.gated_members] == [("INDEX", ["paternal"])]
    assert indication.disease_haplotype_resolved is False
    assert {embryo.call for embryo in indication.embryos} == {"uninformative"}


def test_embryos_recorded_under_her_first_sample_alone_are_called_from_her_second(monkeypatch) -> None:
    # No child names the sample the file holds.
    context = _context(mother_of=dict.fromkeys(MOTHER_OF, "MOTHER"))

    indication = _analysis(monkeypatch, CARRIED, context=context)

    called = [_embryo(indication, name) for name in ("E3", "E4")]
    assert [embryo.call for embryo in called] == ["affected_or_at_risk", "unaffected_non_carrier"]
    assert [embryo.qc_verdict.status for embryo in called if embryo.qc_verdict] == ["pass", "pass"]


# Both samples of the affected mother and her healthy father, who gave her homolog 0. Her other
# sample shares only that one with him: read as his relative it would be an affected person
# without the disease haplotype.
BOTH_HER_SAMPLES = {
    "context": _context(affected=("MOTHER", "MOTHER2")),
    "her_samples": ("MOTHER", "MOTHER2"),
    "grandfather": True,
}


def test_the_affected_mother_s_other_sample_leaves_the_disease_haplotype_as_it_is(monkeypatch) -> None:
    indication = _analysis(monkeypatch, CARRIED, **BOTH_HER_SAMPLES)

    assert [(h.origin, h.homolog) for h in indication.disease_haplotypes] == [("maternal", "1")]
    assert {name: _embryo(indication, name).call for name in ("E3", "E4")} == {
        "E3": "unaffected_non_carrier",
        "E4": "affected_or_at_risk",
    }


def test_her_other_sample_does_not_pick_the_haplotype_of_an_index_crossing_over_in_the_roi(monkeypatch) -> None:
    # The index carries her homolog 1 before the crossover and 0 after it: either can be the
    # disease haplotype, so none is resolved.
    indication = _analysis(
        monkeypatch, {**CARRIED, "INDEX": Child(1, 1, maternal_crossover=30_550_000)}, **BOTH_HER_SAMPLES
    )

    assert (indication.disease_haplotype_resolved, indication.disease_haplotypes) == (False, [])
    assert {embryo.call for embryo in indication.embryos} == {"uninformative"}
