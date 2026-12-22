"""What a VCF says of itself: the primary chromosomes' lengths and the annotation fields its header
declares, and the chromosomes its records lie on.

A package's validation reads every VCF to its end once (``family_package_common.
read_package_vcf_whole``) and takes this from the same read; the checks of a delivery's content
(``family_package_content_checks``) and of its assembly (``assembly_lengths``) are made of it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
import re
from typing import Any

from .assembly_lengths import NUCLEAR_CHROMOSOMES
from .data_scope import normalize_chromosome
from .variant_annotation_parser import AnnotationHeaderState, declared_annotation_fields, update_annotation_header_state

_CONTIG = re.compile(r"##contig=<(.*)>")
_CONTIG_ID = re.compile(r"(?:^|,)ID=([^,]+)")
_CONTIG_LENGTH = re.compile(r"(?:^|,)length=(\d+)(?:,|$)")


def contig_length(line: str) -> tuple[str, int] | None:
    """The primary chromosome a ``##contig`` line declares, and its length; None for any other
    line, a contig that is no primary chromosome, and one without a length."""
    contig = _CONTIG.match(line)
    if contig is None:
        return None
    name, length = _CONTIG_ID.search(contig[1]), _CONTIG_LENGTH.search(contig[1])
    if name is None or length is None:
        return None
    chromosome = normalize_chromosome(name[1]).upper()
    return (chromosome, int(length[1])) if chromosome in NUCLEAR_CHROMOSOMES else None


def contig_lengths(lines: Iterable[str]) -> dict[str, int]:
    """The primary chromosomes' lengths a VCF's header ``lines`` declare, by chromosome."""
    return dict(declared for line in lines if (declared := contig_length(line)) is not None)


@dataclass(frozen=True)
class VcfContent:
    """``contig_lengths``: the primary chromosomes' lengths the header declares; ``annotation_fields``:
    its INFO keys and the fields of its CSQ or ANN entries; ``chromosomes``: the primary
    chromosomes its records lie on."""

    contig_lengths: dict[str, int] = field(default_factory=dict)
    annotation_fields: frozenset[str] = frozenset()
    chromosomes: frozenset[str] = frozenset()

    def as_json(self) -> dict[str, Any]:
        return {
            "contig_lengths": self.contig_lengths,
            "annotation_fields": sorted(self.annotation_fields),
            "chromosomes": sorted(self.chromosomes),
        }

    @classmethod
    def from_json(cls, stored: dict[str, Any]) -> VcfContent:
        return cls(
            contig_lengths=stored["contig_lengths"],
            annotation_fields=frozenset(stored["annotation_fields"]),
            chromosomes=frozenset(stored["chromosomes"]),
        )


class VcfContentReader:
    """Takes ``VcfContent`` from a VCF's lines, given in the file's order."""

    def __init__(self) -> None:
        self._lengths: dict[str, int] = {}
        self._annotation = AnnotationHeaderState()
        self._contigs: set[str] = set()
        # How a record on the same contig as the one before begins: its CHROM column with the
        # tab after it (a line end before the first). A sorted file names one contig for millions
        # of records in a row, and a line that begins so holds nothing new here.
        self.on = "\n"

    def header_line(self, line: str) -> None:
        if line.startswith("##INFO"):
            update_annotation_header_state(self._annotation, line.strip())
        elif (declared := contig_length(line.strip())) is not None:
            self._lengths[declared[0]] = declared[1]

    def record_line(self, line: str) -> None:
        contig = line.partition("\t")[0]
        self.on = contig + "\t"
        self._contigs.add(contig)

    def content(self) -> VcfContent:
        on = {normalize_chromosome(contig).upper() for contig in self._contigs}
        return VcfContent(
            contig_lengths=self._lengths,
            annotation_fields=declared_annotation_fields(self._annotation),
            chromosomes=frozenset(on.intersection(NUCLEAR_CHROMOSOMES)),
        )
