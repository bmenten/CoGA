// The second hits of an SV, a line per gene: each small variant and other SV that hits the gene's other copy,
// or may, by name, with its phase and a link to it in its own list; a few by name, the rest behind their number.
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type {
  SvSecondHitGeneOut,
  SvSmallVariantPartnerOut,
  SvStructuralPartnerOut,
} from '../../../lib/apiSchema.generated';
import SvSecondHits from '../SvSecondHits';

const small = (place: number, fields: Partial<SvSmallVariantPartnerOut> = {}): SvSmallVariantPartnerOut => ({
  variant_id: `1-${place}-A-G`,
  chr: '1',
  start: place,
  end: place,
  phase: 'unknown',
  phase_evidence: null,
  hgvsc: null,
  hgvsp: null,
  ...fields,
});

const structural = (fields: Partial<SvStructuralPartnerOut> = {}): SvStructuralPartnerOut => ({
  variant_id: '1-400-900-DEL---',
  chr: '1',
  start: 400,
  end: 900,
  phase: 'trans',
  phase_evidence: 'read',
  source: 'sniffles',
  sv_type: 'DEL',
  copy_change: 'loss',
  overlap: {
    gene: 'GENEA',
    transcript_id: 'TX_GENEA',
    mane_select: true,
    exon_count: 27,
    exons: [3, 4, 5],
    introns: [3, 4],
    whole_transcript: false,
    ends_inside: 2,
    covers_five_prime_end: false,
  },
  ...fields,
});

const gene = (symbol: string, partners: Partial<SvSecondHitGeneOut>): SvSecondHitGeneOut => ({
  gene: symbol,
  small_variants: [],
  structural_variants: [],
  ...partners,
});

const renderHits = (genes: SvSecondHitGeneOut[] | null, props: { analysis?: string | null } = {}) =>
  render(<SvSecondHits genes={genes} familyId="F1" projectId="P1" analysis={null} {...props} />);

const lines = (container: HTMLElement) =>
  [...container.querySelectorAll('.variant-card-diseases')].map((line) => line.textContent);

describe('SvSecondHits', () => {
  it('names each second hit of a gene with its phase and what that rests on', () => {
    const { container } = renderHits([
      gene('GENEA', {
        small_variants: [
          small(150, { hgvsc: 'NM_1.2:c.150A>G', hgvsp: 'NP_1.2:p.Lys50Arg', phase: 'trans', phase_evidence: 'segregation' }),
        ],
        structural_variants: [structural()],
      }),
      gene('GENEB', { small_variants: [small(700)] }),
    ]);
    expect(lines(container)).toEqual([
      'Second hit in GENEAc.150A>G · p.Lys50Arg In trans · by segregationdeletion of exons 3–5 of 27 In trans · read-backed',
      // Without HGVS, by its ID; a phase nobody knows is said as such.
      'Second hit in GENEB1-700-A-G Not resolved by reads or segregation',
    ]);
    expect(screen.getByText('deletion of exons 3–5 of 27').parentElement).toHaveAttribute(
      'title',
      'DEL chr1:400-900 · sniffles',
    );
  });

  it('opens each in its own list, at its place and in the analysis the SV is of, in a new tab', () => {
    renderHits([gene('GENEA', { small_variants: [small(150)], structural_variants: [structural()] })], {
      analysis: 'long_read_wgs',
    });
    const search = (start: number, end: number) => `locus=1%3A${start}-${end}&analysis=long_read_wgs&project_id=P1`;
    const variant = screen.getByRole('link', { name: '1-150-A-G' });
    expect(variant).toHaveAttribute('href', `/families/F1/small-variants?${search(150, 150)}`);
    expect(variant).toHaveAttribute('target', '_blank');
    expect(screen.getByRole('link', { name: 'deletion of exons 3–5 of 27' })).toHaveAttribute(
      'href',
      `/families/F1/structural-variants?${search(400, 900)}`,
    );
  });

  it('names three, those in trans first, and opens the rest from their number', () => {
    const { container } = renderHits([
      gene('GENEA', { small_variants: [100, 110, 120, 130].map((place) => small(place)) }),
      gene('GENEB', { small_variants: [small(700, { phase: 'trans', phase_evidence: 'read' })] }),
    ]);
    const named = () => screen.getAllByRole('link').map((link) => link.textContent);
    expect(named()).toEqual(['1-700-A-G', '1-100-A-G', '1-110-A-G']);

    fireEvent.click(screen.getByRole('button', { name: '+2 more second hits' }));
    expect(named()).toHaveLength(5);
    expect(lines(container)).toHaveLength(2);

    fireEvent.click(screen.getByRole('button', { name: 'Fewer second hits' }));
    expect(named()).toHaveLength(3);
  });

  it.each([[null], [[]]])('shows nothing for an SV without one', (genes) => {
    const { container } = renderHits(genes);
    expect(container).toBeEmptyDOMElement();
  });
});
