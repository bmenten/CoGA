import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { OneOfTwoAllelesOut } from '../../../lib/apiSchema.generated';
import { svSecondHit } from '../../../test/variants';
import OneOfTwoAlleles from '../OneOfTwoAlleles';
import type { SvSecondHit } from '../smallVariantTypes';

const WORDS = 'One of two alleles (recessive disease)';

const label = (fields: Partial<OneOfTwoAllelesOut> = {}): OneOfTwoAllelesOut => ({
  genes: [{ gene: 'GENE1', recessive: ['ClinGen Definitive', 'GenCC Strong'], limited_dominant: [] }],
  second_small_variant: 'not_sought',
  svs_not_read: false,
  ...fields,
});

const renderLabel = (shown: OneOfTwoAllelesOut, svHit: SvSecondHit | null = null, locationSearch = '') =>
  render(
    <OneOfTwoAlleles
      label={shown}
      svSecondHit={svHit}
      familyId="FAM 1"
      projectId="P1"
      locationSearch={locationSearch}
    />,
  );

/** What the words say on focus. */
const note = (shown: OneOfTwoAllelesOut, svHit: SvSecondHit | null = null): string => {
  const { unmount } = renderLabel(shown, svHit);
  fireEvent.focus(screen.getByText(WORDS));
  const text = screen.getByRole('tooltip').textContent ?? '';
  unmount();
  return text;
};

describe('OneOfTwoAlleles', () => {
  it('says on hover or focus which curations are recessive only, where a second change can lie and what the search did', () => {
    renderLabel(label());
    const words = screen.getByText(WORDS);
    expect(words).toHaveClass('one-of-two-alleles');
    expect(screen.queryByRole('tooltip')).toBeNull();

    fireEvent.mouseEnter(words);

    expect(screen.getByRole('tooltip')).toHaveTextContent(
      'GENE1 is curated for recessive disease only (ClinGen Definitive, GenCC Strong). ' +
        'One altered copy alone does not explain it. ' +
        'A second change can lie where this list does not show it: deep in an intron, an SV, a repeat, a poorly read exon. ' +
        'This search did not look for a second small variant.',
    );
  });

  it('says whether the search found no second small variant, or stopped before it could', () => {
    expect(note(label({ second_small_variant: 'none_found' }))).toContain(
      'This search looked for a pair with a second small variant among its results and found none. Its filters can hide one.',
    );
    expect(note(label({ second_small_variant: 'search_cut_short' }))).toContain(
      'This search stopped at its limit, so it can have missed a second small variant.',
    );
  });

  it('names an SV that counts as a second hit with its gene and phase, one on the same allele as no second hit, and none that does not count', () => {
    const counted = (phase: SvSecondHit['phase']) => svSecondHit({ gene: 'GENE2', sv_types: ['DEL'], phase });

    expect(note(label(), counted('trans'))).toContain('An SV in GENE2 counts as a possible second hit: DEL, on the other allele.');
    expect(note(label(), counted('unknown'))).toContain('An SV in GENE2 counts as a possible second hit: DEL, phase unknown.');
    const inCis = note(label(), counted('cis'));
    expect(inCis).toContain('An SV in GENE2 (DEL) lies on the same allele, so it does not hit the other one.');
    expect(inCis).not.toContain('second hit');
    expect(note(label(), svSecondHit({ sv_types: ['DEL'], counted: false }))).not.toContain('An SV in');
    expect(note(label())).not.toContain('SVs of the family');
    expect(note(label({ svs_not_read: true }))).toContain('The SVs of the family could not be read.');
  });

  it('says beside the words when a dominant disease with limited evidence is described', () => {
    const line = 'Dominant disease described too, limited evidence';
    const { unmount } = renderLabel(label());
    expect(screen.queryByText(line)).toBeNull();
    unmount();

    const limited = label({ genes: [{ gene: 'GENE1', recessive: ['GenCC Definitive'], limited_dominant: ['GenCC Limited'] }] });
    renderLabel(limited);
    fireEvent.focus(screen.getByText(WORDS));

    expect(screen.getByText(line)).toBeInTheDocument();
    expect(screen.getByRole('tooltip')).toHaveTextContent(
      'A dominant disease of GENE1 is described too, with limited evidence (GenCC Limited).',
    );
  });

  it('opens the family’s small variants of its genes, up to 2 % and whatever their consequence, in the analysis read', () => {
    const genes = ['GENE1', 'GENE2'].map((gene) => ({ gene, recessive: ['GenCC Definitive'], limited_dominant: [] }));
    renderLabel(label({ genes }), null, '?analysis=short_read_wgs&impact=HIGH&gene=GENE9');

    const link = screen.getByRole('link', { name: 'Look for a second variant' });

    expect(link).toHaveAttribute('target', '_blank');
    const [path, search] = (link.getAttribute('href') ?? '').split('?');
    expect(path).toBe('/families/FAM%201/small-variants');
    expect(Object.fromEntries(new URLSearchParams(search))).toEqual({
      page: '1',
      page_size: '100',
      project_id: 'P1',
      analysis: 'short_read_wgs',
      gene: 'GENE1,GENE2',
      max_gnomad_af: '0.02',
      max_gnomad_popmax_af: '0.02',
      // Every variant is listed, the pairs among them grouped.
      inheritance: 'all_compound_het_grouped',
      clinvar_pathogenic_override: 'true',
      prioritize: 'false',
    });
  });
});
