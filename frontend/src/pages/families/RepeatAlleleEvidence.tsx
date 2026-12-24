import React, { useState } from 'react';
import InfoTip from '../../components/InfoTip';
import { alleleFraction, alleleLength } from '../../lib/repeatAlleleEvidence';
import { repeatParentWord } from '../../lib/repeatParents';
import { formatCorrectedCounts } from '../../lib/repeatStatus';
import type { ApiFamilyMember, ApiRepeatExpansionAllele, ApiRepeatExpansionRow } from '../../lib/apiTypes';
import { FindingMore } from './FindingCard';

/** The motifs with a colour of their own, the locus's most frequent first; the rest share one. */
const COLOURED_MOTIFS = 3;

/** The locus's motifs by the bases they make up in the family, so a motif keeps its colour in every allele. */
const motifsByLength = (alleles: ApiRepeatExpansionAllele[]): string[] => {
  const bases = new Map<string, number>();
  alleles.forEach((allele) =>
    allele.motif_spans.forEach(({ motif, start, end }) =>
      bases.set(motif, (bases.get(motif) ?? 0) + end - start),
    ),
  );
  return Array.from(bases.keys()).sort(
    (left, right) => (bases.get(right) ?? 0) - (bases.get(left) ?? 0) || left.localeCompare(right),
  );
};

const motifClass = (motifs: string[], motif: string): string => {
  const rank = motifs.indexOf(motif);
  return `repeat-motif--${rank < COLOURED_MOTIFS ? rank + 1 : 'other'}`;
};

/** Where each motif lies in one allele, over its own length: a stretch no motif matches stays empty. */
const MotifBar: React.FC<{ allele: ApiRepeatExpansionAllele; motifs: string[] }> = ({ allele, motifs }) => {
  const spans = allele.motif_spans;
  if (!spans.length) return <>—</>;
  const length = Math.max(allele.bp_length ?? 0, ...spans.map((span) => span.end));
  const describe = ({ motif, start, end }: (typeof spans)[number]) => `${motif} ${start + 1}–${end}`;
  return (
    <svg
      className="repeat-motif-bar"
      viewBox={`0 0 ${length} 1`}
      preserveAspectRatio="none"
      role="img"
      aria-label={`Motifs by position: ${spans.map(describe).join(', ')}`}
    >
      {spans.map((span) => (
        <rect
          key={span.start}
          className={motifClass(motifs, span.motif)}
          x={span.start}
          width={span.end - span.start}
          height={1}
        >
          <title>{describe(span)}</title>
        </rect>
      ))}
    </svg>
  );
};

/**
 * What each allele's count rests on, as TRGT gives it, folded under the repeat's card: the
 * allele's length and its range, the reads that span it, its purity and methylation, and where
 * each motif lies. Information beside the call: none of it changes the status.
 */
const RepeatAlleleEvidence: React.FC<{ row: ApiRepeatExpansionRow; members: ApiFamilyMember[] }> = ({
  row,
  members,
}) => {
  const [open, setOpen] = useState(false);
  return (
    <FindingMore title="Allele evidence" open={open} onToggle={setOpen}>
      <AlleleTable row={row} members={members} />
    </FindingMore>
  );
};

const AlleleTable: React.FC<{ row: ApiRepeatExpansionRow; members: ApiFamilyMember[] }> = ({ row, members }) => {
  const calls = members.flatMap((member) => row.calls[member.sample_id] ?? []);
  const motifs = motifsByLength(calls.flatMap((call) => call.alleles));
  return (
    <div className="repeat-allele-evidence">
      <table className="analysis-table" aria-label={`Allele evidence of ${row.display_name}`}>
        <thead>
          <tr>
            <th scope="col">Sample</th>
            <th scope="col">Repeats</th>
            <th scope="col">
              <InfoTip
                staticChild
                label="The parent the allele fits, within one repeat unit in length. An expanded allele can fit at another length. Either: it fits both, or one of them is not compared. Not told: that parent shows one length, so an allele may not have been read. Empty: no parent to compare, or a call that cannot be compared."
              >
                Parent
              </InfoTip>
            </th>
            <th scope="col">
              <InfoTip staticChild label="The allele's length in bases, with the range of lengths TRGT gives it.">
                Length
              </InfoTip>
            </th>
            <th scope="col">
              <InfoTip staticChild label="The reads that span the whole allele.">Reads</InfoTip>
            </th>
            <th scope="col">
              <InfoTip staticChild label="How much of the allele matches the locus's motifs.">Purity</InfoTip>
            </th>
            <th scope="col">
              <InfoTip staticChild label="The allele's mean CpG methylation; empty when the reads carry none.">
                Methylation
              </InfoTip>
            </th>
            <th scope="col">
              <InfoTip
                staticChild
                label="Where each motif lies, from the allele's start to its end. Every bar fills the column, whatever the allele's length."
              >
                Motifs
              </InfoTip>
            </th>
          </tr>
        </thead>
        <tbody>
          {calls.flatMap((call) =>
            call.alleles.map((allele, index) => (
              <tr key={`${call.sample}-${index}`}>
                {index === 0 ? (
                  <th scope="rowgroup" rowSpan={call.alleles.length}>
                    {call.sample}
                  </th>
                ) : null}
                <td>{formatCorrectedCounts([allele.repeat_count], [allele.trgt_repeat_count]) ?? '—'}</td>
                <td>{repeatParentWord(allele, call.parental_fit)}</td>
                <td>{alleleLength(allele) ?? '—'}</td>
                <td>{allele.support_reads ?? '—'}</td>
                <td>{alleleFraction(allele.purity) ?? '—'}</td>
                <td>{alleleFraction(allele.methylation) ?? '—'}</td>
                <td className="repeat-motif-cell">
                  <MotifBar allele={allele} motifs={motifs} />
                </td>
              </tr>
            )),
          )}
        </tbody>
      </table>
      {motifs.length ? (
        <ul className="repeat-motif-legend" aria-label="Motif colours">
          {motifs.slice(0, COLOURED_MOTIFS).map((motif) => (
            <li key={motif}>
              <span className={`repeat-motif-swatch ${motifClass(motifs, motif)}`} />
              {motif}
            </li>
          ))}
          {motifs.length > COLOURED_MOTIFS ? (
            <li>
              <span className="repeat-motif-swatch repeat-motif--other" />
              {motifs.slice(COLOURED_MOTIFS).join(', ')}
            </li>
          ) : null}
        </ul>
      ) : null}
      <p className="table-subtle">As TRGT gives them, but for the parent, which CoGA reads; none of these values changes the status.</p>
    </div>
  );
};

export default RepeatAlleleEvidence;
