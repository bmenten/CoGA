import React, { useState, type MouseEvent, type FocusEvent } from 'react';
import type { SvSecondHitSvOut } from '../../lib/apiSchema.generated';
import type { SvSecondHit } from './smallVariantTypes';
import { formatLocus } from './smallVariantResultUtils';

// How many of a gene's SVs the tooltip names; the rest are counted.
const LISTED_SVS = 5;

// The place of the SNV inside a deletion and a shared phase set are direct evidence;
// segregation is inferred.
const EVIDENCE_PHRASES: Record<string, string> = {
  only_copy: ' (this SNV is on the only copy left)',
  read: ' by read phasing',
  segregation: ' by segregation',
};
const evidencePhrase = (evidence?: string | null) => EVIDENCE_PHRASES[evidence ?? ''] ?? '';

// The SVs that tell most about this SNV first: a copy loss in trans (it unmasks the SNV),
// then trans, cis, unknown phase, and last an SV that does not count.
const svRank = (sv: SvSecondHitSvOut) => {
  if (sv.not_counted) return 4;
  if (sv.phase === 'trans') return sv.copy_loss ? 0 : 1;
  return sv.phase === 'cis' ? 2 : 3;
};

const describeSv = (sv: SvSecondHitSvOut) => {
  const name = `${sv.sv_type} ${formatLocus(sv)}`;
  const zygosity = sv.affected_zygosity ? ` (${sv.affected_zygosity})` : '';
  const phased = sv.phase === 'trans' || sv.phase === 'cis';
  const verdicts = [
    phased ? `in ${sv.phase}${evidencePhrase(sv.phase_evidence)}` : null,
    !phased && !sv.not_counted ? 'phase unknown' : null,
    sv.not_counted ? `not counted: ${sv.not_counted}` : null,
  ].filter(Boolean);
  return `${name}${zygosity}, ${verdicts.join(', ')}`;
};

// Each SV with its own phase, or why it does not count, the most telling first, as one
// sentence of the tooltip; nothing for a single SV, which the first sentence describes.
const describeSvs = (svs: SvSecondHitSvOut[]) => {
  if (svs.length < 2) return '';
  const ranked = [...svs].sort((a, b) => svRank(a) - svRank(b));
  const listed = ranked.slice(0, LISTED_SVS).map(describeSv);
  const more = ranked.length - listed.length;
  return ` Each SV: ${listed.join('; ')}${more > 0 ? `; and ${more} more` : ''}.`;
};

// What the SVs that count mean for the gene, by the phase drawn from theirs.
const describePhase = (hit: SvSecondHit) => {
  const how = evidencePhrase(hit.phase_evidence);
  const several = hit.sv_count > 1;
  if (hit.deletion_unmasked) {
    const biallelic =
      hit.phase_evidence === 'only_copy'
        ? 'around this SNV, which is on the only copy left: the gene is effectively biallelic.'
        : `in trans${how} with this heterozygous SNV — the deletion removes the other allele, ` +
          'so the gene is effectively biallelic.';
    return `${several ? ', among them a deletion' : ''} ${biallelic}`;
  }
  const candidates = several
    ? ' — possible cross-type second hits.'
    : ' — a possible cross-type second hit.';
  if (hit.phase === 'trans')
    return (
      `${candidates} ${several ? 'At least one is' : 'It is'} in trans (on the other allele)${how}` +
      ' — a compound-heterozygous candidate.'
    );
  if (hit.phase === 'cis')
    return (
      `${candidates} ${several ? 'Every one' : 'It'} is in cis (the same allele as this SNV)${how}.`
    );
  return candidates;
};

const explain = (hit: SvSecondHit) => {
  const several = hit.sv_count > 1;
  const kind = hit.deletion_unmasked ? 'a deletion' : 'a structural variant';
  const zygosity = hit.affected_zygosity ? ` · ${hit.affected_zygosity}` : '';
  const hitBy =
    `This gene is also hit by ${several ? `${hit.sv_count} structural variants` : kind}` +
    ` (${hit.sv_types.join(', ')}${zygosity})`;
  if (hit.counted) return `${hitBy}${describePhase(hit)}${describeSvs(hit.svs)}`;
  const why = several
    ? 'None counts as a second hit.'
    : `It does not count as a second hit: ${hit.svs[0].not_counted}.`;
  return `${hitBy}. ${why}${describeSvs(hit.svs)}`;
};

/**
 * Flags a small variant whose gene is also hit by a structural variant — the cross-type
 * "second hit" that can complete a recessive genotype. A deletion in trans with the SNV
 * (deletion_unmasked) is the headline: the deletion removes the other allele, so the pair is
 * effectively biallelic, whatever the gene's other SVs are.
 *
 * The badge is on every variant whose gene an SV overlaps. One whose SVs do not count as a
 * second hit (`counted`: a common or weak one, a gain of the whole gene) is grey, and the
 * tooltip says why. Each SV has its own phase (`svs`); the chip shows the gene's, drawn from
 * those that count, and the tooltip lists them when there are several: one SV's phase never
 * stands for all.
 *
 * The explanation is shown via a fixed-position hover/focus tooltip rather than the native
 * `title` attribute: the badge's inline SVG icon swallows the pointer, so `title` never
 * fired, and a fixed tooltip also escapes the variant table's scroll clipping.
 */
const SvSecondHitBadge: React.FC<{ hit?: SvSecondHit | null; href?: string | null }> = ({
  hit,
  href,
}) => {
  const [tip, setTip] = useState<{ top: number; left: number } | null>(null);
  if (!hit) return null;

  const phase = hit.phase === 'trans' || hit.phase === 'cis' ? hit.phase : '';
  const byReads = hit.phase_evidence === 'read';
  // The click target is not obvious from a badge, so the tooltip that explains the
  // pattern also says where it goes.
  const message = href
    ? `${explain(hit)} Opens the family's structural variants for this gene in a new tab.`
    : explain(hit);

  const showTip = (event: MouseEvent<HTMLElement> | FocusEvent<HTMLElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    setTip({ top: rect.bottom + 6, left: rect.left });
  };
  const hideTip = () => setTip(null);

  const className = [
    'sv-second-hit-badge',
    hit.counted ? '' : 'sv-second-hit-badge--not-counted',
    hit.counted && hit.has_deletion ? 'sv-second-hit-badge--del' : '',
    hit.deletion_unmasked ? 'sv-second-hit-badge--unmasked' : '',
    href ? 'sv-second-hit-badge--link' : '',
  ]
    .filter(Boolean)
    .join(' ');

  const body = (
    <>
      SV: {hit.sv_types.join(', ')}
      {hit.sv_count > 1 ? ` ×${hit.sv_count}` : ''}
      {phase ? (
        <span className={`sv-second-hit-phase${byReads ? ' sv-second-hit-phase--read' : ''}`}>
          {phase}
          {byReads ? '✓' : ''}
        </span>
      ) : null}
      {hit.counted ? null : <span className="sv-second-hit-phase">not counted</span>}
    </>
  );

  return (
    <>
      {href ? (
        // New tab, like the other genome links, so the filtered variant list survives.
        <a
          className={className}
          href={href}
          target="_blank"
          rel="noreferrer"
          aria-label={message}
          onMouseEnter={showTip}
          onMouseLeave={hideTip}
          onFocus={showTip}
          onBlur={hideTip}
        >
          {body}
        </a>
      ) : (
        // A button, so keyboard users can reach the explanation, as with the link; it
        // has no action of its own.
        <button
          type="button"
          className={className}
          aria-label={message}
          onMouseEnter={showTip}
          onMouseLeave={hideTip}
          onFocus={showTip}
          onBlur={hideTip}
        >
          {body}
        </button>
      )}
      {tip ? (
        <span
          className="sv-second-hit-tooltip"
          style={{ top: tip.top, left: tip.left }}
          role="tooltip"
        >
          {message}
        </span>
      ) : null}
    </>
  );
};

export default SvSecondHitBadge;
