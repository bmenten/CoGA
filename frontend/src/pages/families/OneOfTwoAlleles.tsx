import React from 'react';
import InfoTip from '../../components/InfoTip';
import type { OneOfTwoAllelesOut } from '../../lib/apiSchema.generated';
import { ANALYSIS_PARAM } from '../../lib/familyAnalyses';
import { ONE_OF_TWO_ALLELES } from '../../lib/oneOfTwoAlleles';
import { raw, routePath } from '../../lib/routePath';
import { buildSmallVariantQueryParams, createEmptySmallFilters } from './smallVariantFilterState';
import type { SvSecondHit } from './smallVariantTypes';

// What the search did about a second small variant.
const SECOND_SMALL_VARIANT: Record<OneOfTwoAllelesOut['second_small_variant'], string> = {
  not_sought: 'This search did not look for a second small variant.',
  none_found: 'This search looked for a pair with a second small variant among its results and found none. Its filters can hide one.',
  search_cut_short: 'This search stopped at its limit, so it can have missed a second small variant.',
};

// An SV that counts as a second hit in the gene, by the allele it lies on.
const explainSv = ({ gene, sv_types, phase }: SvSecondHit): string => {
  const types = sv_types.join(', ');
  return phase === 'cis'
    ? `An SV in ${gene} (${types}) lies on the same allele, so it does not hit the other one.`
    : `An SV in ${gene} counts as a possible second hit: ${types}, ${phase === 'trans' ? 'on the other allele' : 'phase unknown'}.`;
};

const explain = (label: OneOfTwoAllelesOut, svSecondHit: SvSecondHit | null): string =>
  [
    ...label.genes.map(({ gene, recessive }) => `${gene} is curated for recessive disease only (${recessive.join(', ')}).`),
    'One altered copy alone does not explain it.',
    ...label.genes
      .filter(({ limited_dominant }) => limited_dominant.length)
      .map(
        ({ gene, limited_dominant }) =>
          `A dominant disease of ${gene} is described too, with limited evidence (${limited_dominant.join(', ')}).`,
      ),
    'A second change can lie where this list does not show it: deep in an intron, an SV, a repeat, a poorly read exon.',
    SECOND_SMALL_VARIANT[label.second_small_variant],
    svSecondHit?.counted ? explainSv(svSecondHit) : null,
    label.svs_not_read ? 'The SVs of the family could not be read.' : null,
  ]
    .filter(Boolean)
    .join(' ');

interface Props {
  label: OneOfTwoAllelesOut;
  svSecondHit: SvSecondHit | null;
  familyId?: string;
  projectId?: string;
  // The page's own search: the opened list reads the analysis it names.
  locationSearch: string;
}

/**
 * The family's small variants of `genes` up to 2 % in the population, whatever their consequence,
 * the compound-het pairs among them grouped: the population cut-off of the *Compound het* preset.
 */
const secondVariantHref = (genes: string[], { familyId, projectId, locationSearch }: Omit<Props, 'label' | 'svSecondHit'>) => {
  if (!familyId) return null;
  const filters = {
    ...createEmptySmallFilters(),
    gene: genes.join(','),
    max_gnomad_af: '0.02',
    max_gnomad_popmax_af: '0.02',
    inheritance: 'all_compound_het_grouped',
  };
  const analysis = new URLSearchParams(locationSearch).get(ANALYSIS_PARAM);
  const params = buildSmallVariantQueryParams(filters, {}, 1, projectId, analysis);
  return routePath`/families/${familyId}/small-variants${raw(`?${params.toString()}`)}`;
};

/**
 * One copy of a small variant in genes known for recessive disease alone (backend
 * `one_of_two_alleles.py`): the words, with what is known of the genes and of a second hit on hover
 * or focus, and the way to look for a second variant.
 */
const OneOfTwoAlleles: React.FC<Props> = ({ label, svSecondHit, ...page }) => {
  const href = secondVariantHref(
    label.genes.map(({ gene }) => gene),
    page,
  );
  return (
    <div className="variant-card-diseases">
      <InfoTip staticChild className="variant-card-term one-of-two-alleles" label={explain(label, svSecondHit)}>
        {ONE_OF_TWO_ALLELES}
      </InfoTip>
      {label.genes.some(({ limited_dominant }) => limited_dominant.length) ? (
        <span className="variant-card-empty-note">Dominant disease described too, limited evidence</span>
      ) : null}
      {href ? (
        <a href={href} target="_blank" rel="noreferrer" className="table-link">
          Look for a second variant
        </a>
      ) : null}
    </div>
  );
};

export default OneOfTwoAlleles;
