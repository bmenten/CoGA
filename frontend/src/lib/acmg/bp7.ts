// BP7: a silent or intronic variant with no predicted splice effect, as ClinGen's splicing
// recommendations apply it (Walker et al. 2023, Am J Hum Genet 110:1046): only with a SpliceAI
// score that predicts no effect, for a synonymous variant away from the exon's edges, and for an
// intronic variant at or beyond +7 / -21 of the splice sites. Conservation is not read.

import { hgvsWithoutAccession } from '../hgvs';
import { SPLICEAI_NO_IMPACT } from './inSilico';
import type { AcmgVariantInput } from './evaluate';
import type { AcmgSuggestion } from './types';

// The first intronic positions outside the donor (+) and the acceptor (-) splice region.
export const BP7_DONOR_OFFSET = 7;
export const BP7_ACCEPTOR_OFFSET = 21;
const bound = (side: string) => (side === '+' ? BP7_DONOR_OFFSET : BP7_ACCEPTOR_OFFSET);

/** Where a variant lies for BP7: outside the splice regions, inside one, or not known. */
export type Bp7Site = 'outside' | 'inside' | 'unknown';

// An intronic position of an HGVS c. description: the exon base it is counted from, the side
// (+ after the donor, - before the acceptor) and the distance.
const INTRONIC_POSITION = /^([-*]?\d+)([+-])(\d+)$/;

/**
 * Where an intronic variant lies, read from its HGVS c. description on the transcript its
 * consequence is of (`c.100+7A>G`, `c.101-30_101-28del`, `c.-12+30G>A`, `c.*45-30del`): inside a
 * splice region when an end is nearer than +7 or -21, wherever the other end is; outside when
 * each end is at or beyond its bound, counted from the same edge of the same exon. Not known
 * otherwise: without a c. description, for an end that is no intronic position, and for a range
 * counted from two exon edges.
 */
export function intronicSite(hgvsc: string | null | undefined): Bp7Site {
  const positions = /^c\.([^A-Za-z=]+)[A-Za-z=]/.exec(hgvsWithoutAccession(hgvsc) ?? '')?.[1].split('_') ?? [];
  const ends = positions.map((position) => INTRONIC_POSITION.exec(position));
  if (ends.some((end) => end !== null && Number(end[3]) < bound(end[2]))) return 'inside';
  const [first] = ends;
  return first && ends.every((end) => end?.[1] === first[1] && end[2] === first[2]) ? 'outside' : 'unknown';
}

const REGIONS = `+${BP7_DONOR_OFFSET} / -${BP7_ACCEPTOR_OFFSET}`;

// Why the place of a variant of each kind BP7 is for can be unknown.
const UNPLACED = {
  synonymous: "it lies within 3 bases of the exon's edge, where BP7 does not apply at the first base or the last 3 bases",
  intronic: `the annotation gives no HGVS c. position that places it at or beyond ${REGIONS} of the splice sites`,
};

/**
 * BP7 for a synonymous variant or an intronic one. Applied at Supporting when SpliceAI predicts
 * no splice effect and the variant lies outside the splice regions; offered for review when
 * either is not known; argued against by a higher SpliceAI score; not applicable to an intronic
 * variant inside a splice region.
 */
export function bp7Suggestion(variant: AcmgVariantInput, kind: keyof typeof UNPLACED): AcmgSuggestion {
  const splice = variant.spliceai_max;
  const change = hgvsWithoutAccession(variant.hgvsc);
  const what = kind === 'synonymous' ? 'Synonymous variant' : `Intronic variant${change ? ` ${change}` : ''}`;
  // VEP's splice_region_variant on a synonymous variant: one of the 3 exon bases at either edge,
  // and the term does not say which.
  const atExonEdge = (variant.effect ?? '').toLowerCase().includes('splice_region_variant');
  const site: Bp7Site = kind === 'intronic' ? intronicSite(variant.hgvsc) : atExonEdge ? 'unknown' : 'outside';
  const suggestion = (disposition: AcmgSuggestion['disposition'], evidence: string): AcmgSuggestion => ({
    code: 'BP7',
    strength: 'supporting',
    evidence,
    disposition,
  });

  if (site === 'inside') {
    return suggestion('not_applicable', `${what} lies in a splice region: BP7 is for positions at or beyond ${REGIONS}.`);
  }
  if (splice != null && splice > SPLICEAI_NO_IMPACT) {
    return suggestion(
      'contraindicated',
      `${what}, but SpliceAI ${splice.toFixed(2)} is above ${SPLICEAI_NO_IMPACT}: a splice effect is not ruled out.`,
    );
  }
  if (splice == null || site === 'unknown') {
    const doubts = [
      ...(splice == null ? ['there is no SpliceAI score in the annotation'] : []),
      ...(site === 'unknown' ? [UNPLACED[kind]] : []),
    ];
    return suggestion('consider', `${what}, but ${doubts.join(', and ')} — check before applying.`);
  }
  return suggestion(
    'applies',
    `${what} with no predicted splice effect (SpliceAI ${splice.toFixed(2)})${
      kind === 'intronic' ? `, at or beyond ${REGIONS} of the splice sites` : ''
    }.`,
  );
}
