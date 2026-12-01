import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import FamilyGenotypeGrid from '../FamilyGenotypeGrid';
import FindingCard, { FindingLinks, FindingMore, type FindingFold } from '../FindingCard';

// A card that is open and not excluded.
const OPEN: FindingFold = { folded: false, toggle: () => undefined, subject: 'GENE1', exclusion: null };

// The anatomy every variant card shares (small and structural variants, repeats, Paraphase,
// mtDNA): the heading, the variant column first and the genotypes second, the footer with the
// actions at the left and the links at the right in one order.
describe('FindingCard', () => {
  it('lays a finding out as every variant card does', () => {
    render(
      <MemoryRouter>
        <FindingCard
          aria-label="HTT repeat"
          rail="pathogenic"
          fold={{ ...OPEN, subject: 'HTT' }}
          heading={<div className="variant-card-headline">HTT</div>}
          tags={<span>Pathogenic</span>}
          columns={[
            { key: 'variant', title: 'Repeat', content: <p>chr4</p> },
            { key: 'genotypes', title: 'Genotypes', content: <p>calls</p> },
          ]}
          actions={<button type="button">Extra info</button>}
          links={<FindingLinks omim="https://www.omim.org/search?search=HTT" />}
        />
      </MemoryRouter>,
    );
    const card = screen.getByRole('article', { name: 'HTT repeat' });
    expect(card).toHaveClass('variant-card', 'variant-card--clinvar-pathogenic');
    expect(card.querySelector('.variant-card-head .variant-card-headtags')).toHaveTextContent('Pathogenic');
    expect(Array.from(card.querySelectorAll('.variant-card-col-title')).map((title) => title.textContent)).toEqual([
      'Repeat',
      'Genotypes',
    ]);
    const footer = card.querySelector('.variant-card-footer') as HTMLElement;
    expect(within(footer).getByRole('button', { name: 'Extra info' }).closest('.variant-card-quick')).not.toBeNull();
    expect(within(footer).getByRole('link', { name: 'OMIM' }).closest('.variant-card-nav')).not.toBeNull();
  });

  it('names an unheaded column for a screen reader, and gives a neutral finding no rail', () => {
    render(
      <FindingCard
        aria-label="GENE1 variant"
        fold={OPEN}
        heading={<div className="variant-card-headline">GENE1</div>}
        columns={[
          { key: 'variant', label: 'Variant', content: <p>chr1:100</p> },
          { key: 'frequencies', title: 'Frequencies', content: <p>0.01</p> },
        ]}
      />,
    );
    const card = screen.getByRole('article', { name: 'GENE1 variant' });
    expect(card).toHaveAttribute('class', 'variant-card finding-card');
    const variant = screen.getByRole('region', { name: 'Variant' });
    expect(variant).toHaveClass('variant-card-col');
    expect(variant.querySelector('.variant-card-col-title')).toBeNull();
    expect(variant).toHaveTextContent('chr1:100');
    const [, frequencies] = Array.from(card.querySelectorAll('.variant-card-col'));
    expect(frequencies).not.toHaveAttribute('aria-label');
    expect(frequencies.querySelector('.variant-card-col-title')).toHaveTextContent('Frequencies');
    // Nothing in the footer, no footer.
    expect(card.querySelector('.variant-card-footer')).toBeNull();
  });

  it('folds any card to its heading and the summary under it', () => {
    const card = (fold: FindingFold) => (
      <FindingCard
        aria-label="GENE1 variant"
        rail="benign"
        className="small-variant-card"
        fold={fold}
        heading={<div className="variant-card-headline">GENE1</div>}
        tags={<span>Benign</span>}
        subhead={<p>Review note</p>}
        columns={[{ key: 'variant', label: 'Variant', content: <p>chr1:100</p> }]}
        actions={<button type="button">Tags &amp; notes</button>}
        more={<details>More</details>}
      />
    );
    const summary = 'c.100A>G · p.Lys34Glu';
    const { rerender } = render(card({ ...OPEN, folded: true, summary }));
    const article = screen.getByRole('article', { name: 'GENE1 variant' });
    expect(article).toHaveAttribute(
      'class',
      'variant-card finding-card variant-card--clinvar-benign small-variant-card variant-card--collapsed',
    );
    expect(Array.from(article.children).map((child) => child.className)).toEqual([
      'variant-card-head',
      'variant-card-collapsed-summary',
    ]);
    expect(article.querySelector('.variant-card-collapsed-summary')).toHaveTextContent(summary);
    expect(article.querySelector('.variant-card-headtags')).toHaveTextContent('Benign');

    // Unfolded, the summary goes and the rest of the card is back.
    rerender(card({ ...OPEN, summary }));
    expect(article).not.toHaveClass('variant-card--collapsed');
    expect(article.querySelector('.variant-card-collapsed-summary')).toBeNull();
    expect(screen.getByText('Review note')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Tags & notes' })).toBeInTheDocument();
  });

  it("marks an excluded finding and shows its bar under the heading, folded or not, in the summary's place", () => {
    const toggle = vi.fn();
    const onUndo = vi.fn();
    const card = (folded: boolean) => (
      <FindingCard
        aria-label="GENE1 variant"
        fold={{
          folded,
          toggle,
          subject: 'GENE1',
          summary: 'c.100A>G',
          exclusion: { tagMetadata: undefined, onUndo, readOnly: false, pending: false },
        }}
        heading={<div className="variant-card-headline">GENE1</div>}
        columns={[{ key: 'variant', label: 'Variant', content: <p>chr1:100</p> }]}
      />
    );
    const { rerender } = render(card(true));
    const article = screen.getByRole('article', { name: 'GENE1 variant' });
    expect(article).toHaveAttribute('class', 'variant-card finding-card variant-card--excluded variant-card--collapsed');
    expect(Array.from(article.children).map((child) => child.className)).toEqual([
      'variant-card-head',
      'variant-card-excluded-bar',
    ]);
    // The bar's button shows the folded card by the card's own fold.
    const show = screen.getByRole('button', { name: 'Show the excluded card of GENE1' });
    expect(show).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(show);
    expect(toggle).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Undo the exclusion of GENE1' }));
    expect(onUndo).toHaveBeenCalledTimes(1);

    rerender(card(false));
    expect(article).toHaveAttribute('class', 'variant-card finding-card variant-card--excluded');
    expect(Array.from(article.children).map((child) => child.className)).toEqual([
      'variant-card-head',
      'variant-card-excluded-bar',
      'variant-card-cols',
    ]);
    expect(screen.getByRole('button', { name: 'Hide the excluded card of GENE1' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  it('shows the sections of More annotations & detail only while it is open', () => {
    const onToggle = vi.fn();
    const { container, rerender } = render(
      <FindingMore open={false} onToggle={onToggle}>
        <p>Gene–disease associations</p>
      </FindingMore>,
    );
    const details = container.querySelector('details.variant-card-more') as HTMLDetailsElement;
    expect(details.querySelector('summary')).toHaveTextContent('More annotations & detail');
    expect(details.querySelector('.variant-card-more-grid')).toBeNull();

    details.open = true;
    fireEvent(details, new Event('toggle'));
    expect(onToggle).toHaveBeenCalledWith(true);

    rerender(
      <FindingMore open onToggle={onToggle}>
        <p>Gene–disease associations</p>
      </FindingMore>,
    );
    expect(details.querySelector('.variant-card-more-grid')).toHaveTextContent('Gene–disease associations');
  });

  it('puts the links in one order, the genome views in a new tab', () => {
    render(
      <MemoryRouter>
        <FindingLinks
          igv={{ href: '/families/F1/igv?locus=chrM%3A1-1', label: 'Open IGV at chrM:1-1' }}
          chromosome={{ href: '/families/F1/chromosome/MT', label: 'Open chromosome view at MT:1' }}
          omim="https://www.omim.org/search?search=MT-TL1"
        >
          <a href="https://www.mitomap.org/">MITOMAP</a>
        </FindingLinks>
      </MemoryRouter>,
    );
    const links = screen.getAllByRole('link');
    expect(links.map((link) => link.textContent)).toEqual(['IGV', 'Chromosome view', 'OMIM', 'MITOMAP']);
    expect(links[0]).toHaveAttribute('target', '_blank');
    expect(links[0]).toHaveAccessibleName('Open IGV at chrM:1-1 (opens in a new tab)');
    expect(links[2]).toHaveAttribute('href', 'https://www.omim.org/search?search=MT-TL1');
    expect(links[2]).toHaveAttribute('target', '_blank');
  });
});

describe('FamilyGenotypeGrid', () => {
  it('writes each member as sex, sample and role, the call, its measurements and its status', () => {
    const { container } = render(
      <FamilyGenotypeGrid
        callLabel="Heteroplasmy"
        columns={[{ key: 'dp', label: 'DP', numeric: true }]}
        withStatus
        entries={[
          { group: 'Mother(s) and children' },
          {
            member: { sample_id: 'PROBAND', role: 'proband', sex: 'female', affected: true },
            tone: 'warn',
            call: '46.0%',
            values: { dp: 420 },
            status: { label: 'Heteroplasmic', tone: 'warn' },
            detail: 'Interruption A2',
          },
          { group: 'Father', empty: 'No father sample' },
        ]}
      />,
    );
    expect(container.querySelector('.variant-card-gthead')).toHaveTextContent('SampleRoleHeteroplasmyDPStatus');
    expect(container.querySelector('.variant-card-gtlist')).toHaveStyle({ '--gt-cols': '4' });
    const line = container.querySelector('.variant-card-gtline') as HTMLElement;
    expect(line).toHaveClass('variant-card-gtline--warn', 'is-affected', 'is-proband');
    expect(line).toHaveTextContent('♀PROBANDproband46.0%420Heteroplasmic');
    expect(within(line).getByText('46.0%')).toHaveClass('variant-card-gtline-gt');
    expect(within(line).getByText('420')).toHaveClass('variant-card-gtline-metric');
    expect(within(line).getByText('Heteroplasmic')).toHaveClass('variant-card-chip--warning');
    expect(screen.getByText('Interruption A2')).toHaveClass('variant-card-gtline-detail');
    expect(Array.from(container.querySelectorAll('.variant-card-gtgroup')).map((group) => group.textContent)).toEqual([
      'Mother(s) and children',
      'Father',
    ]);
    expect(screen.getByText('No father sample')).toBeInTheDocument();
  });

  it('gives a call to review its own chip, apart from one not assessed', () => {
    render(
      <FamilyGenotypeGrid
        callLabel="Alleles"
        withStatus
        entries={[
          {
            member: { sample_id: 'A', role: 'proband' },
            tone: 'review',
            call: '20 / 21',
            status: { label: 'Review', tone: 'review' },
          },
          {
            member: { sample_id: 'B', role: 'mother' },
            tone: 'info',
            call: '12 / 300',
            status: { label: 'Not assessed', tone: 'info' },
          },
        ]}
      />,
    );
    expect(screen.getByText('Review')).toHaveClass('variant-card-chip--review');
    expect(screen.getByText('Not assessed')).toHaveClass('variant-card-chip--impact');
    // An unrecorded sex reads as such.
    expect(screen.getAllByTitle('unknown sex')).toHaveLength(2);
  });
});
