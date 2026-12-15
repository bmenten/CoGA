import { render, screen, waitFor } from '@testing-library/react';
import { expect, test } from 'vitest';

import Pedigree from '../visualizations/Pedigree';
import { estimateLabelWidth } from '../visualizations/pedigreeModel';

const baseRows = [
  { fid: 'F1', iid: 'DAD', pid: '0', mid: '0', sex: '1', phen: '1' },
  { fid: 'F1', iid: 'MOM', pid: '0', mid: '0', sex: '2', phen: '1' },
];

const svgWidth = async (container: HTMLElement): Promise<number> => {
  await waitFor(() =>
    expect(container.querySelector('svg')?.getAttribute('width')).toBeTruthy()
  );
  return Number(container.querySelector('svg')?.getAttribute('width'));
};

const pedigreePositions = (container: HTMLElement) => {
  const positions = new Map<
    string,
    { x: number; y: number; generation: number }
  >();
  [...container.querySelectorAll('[data-pedigree-node]')].forEach((node) => {
    const sampleId = node.getAttribute('data-pedigree-node');
    const transform = node.getAttribute('transform') || '';
    const match = /translate\(([-\d.]+),\s*([-\d.]+)\)/.exec(transform);
    if (!sampleId || !match) return;
    positions.set(sampleId, {
      x: Number(match[1]),
      y: Number(match[2]),
      generation: Number(node.getAttribute('data-generation')),
    });
  });
  return positions;
};

test('draws child sibling groups with compact horizontal spacing', async () => {
  const embryoRows = [
    ...baseRows,
    ...Array.from({ length: 8 }, (_, index) => ({
      fid: 'F1',
      iid: `EMBRYO${index}`,
      pid: 'DAD',
      mid: 'MOM',
      sex: '0',
      phen: '0',
    })),
  ];
  const embryoMembers = embryoRows.map((row) => ({
    sample_id: row.iid,
    role: row.iid.startsWith('EMBRYO') ? 'embryo' : null,
  }));

  const embryoRender = render(
    <Pedigree rows={embryoRows} members={embryoMembers} />
  );
  const compactWidth = await svgWidth(embryoRender.container);
  embryoRender.unmount();

  const childRows = [
    ...baseRows,
    ...Array.from({ length: 8 }, (_, index) => ({
      fid: 'F1',
      iid: `CHILD${index}`,
      pid: 'DAD',
      mid: 'MOM',
      sex: index % 2 === 0 ? '1' : '2',
      phen: '1',
    })),
  ];
  const childRender = render(<Pedigree rows={childRows} />);
  const regularWidth = await svgWidth(childRender.container);

  expect(compactWidth).toBeLessThan(600);
  expect(regularWidth).toBe(compactWidth);
});

test('centers parent couples above wide sibling groups', async () => {
  const rows = [
    ...baseRows,
    ...Array.from({ length: 8 }, (_, index) => ({
      fid: 'F1',
      iid: `CHILD${index}`,
      pid: 'DAD',
      mid: 'MOM',
      sex: index % 2 === 0 ? '1' : '2',
      phen: '1',
    })),
  ];

  const result = render(<Pedigree rows={rows} />);
  await waitFor(() =>
    expect(
      result.container.querySelector('svg')?.getAttribute('width')
    ).toBeTruthy()
  );

  const positions = pedigreePositions(result.container);
  const parentCenter =
    (positions.get('DAD')!.x + positions.get('MOM')!.x) / 2;
  const childXs = Array.from({ length: 8 }, (_, index) =>
    positions.get(`CHILD${index}`)!.x
  );
  const childCenter = (Math.min(...childXs) + Math.max(...childXs)) / 2;

  expect(Math.abs(parentCenter - childCenter)).toBeLessThanOrEqual(2);
});

test('assigns every generation to a chronological horizontal row', async () => {
  const rows = [
    { fid: 'F1', iid: 'GPA', pid: '0', mid: '0', sex: '1', phen: '1' },
    { fid: 'F1', iid: 'GMA', pid: '0', mid: '0', sex: '2', phen: '1' },
    { fid: 'F1', iid: 'FATHER', pid: 'GPA', mid: 'GMA', sex: '1', phen: '1' },
    { fid: 'F1', iid: 'MOTHER', pid: '0', mid: '0', sex: '2', phen: '1' },
    {
      fid: 'F1',
      iid: 'PROBAND',
      pid: 'FATHER',
      mid: 'MOTHER',
      sex: '2',
      phen: '2',
    },
    { fid: 'F1', iid: 'PARTNER', pid: '0', mid: '0', sex: '1', phen: '1' },
    {
      fid: 'F1',
      iid: 'EMBRYO',
      pid: 'PARTNER',
      mid: 'PROBAND',
      sex: '0',
      phen: '0',
    },
  ];

  const result = render(<Pedigree rows={rows} />);
  await waitFor(() =>
    expect(
      result.container.querySelector('svg')?.getAttribute('width')
    ).toBeTruthy()
  );

  const svg = result.container.querySelector('svg');
  const positions = pedigreePositions(result.container);

  expect(svg?.getAttribute('data-generation-count')).toBe('4');
  expect(positions.get('GPA')?.generation).toBe(0);
  expect(positions.get('GMA')?.generation).toBe(0);
  expect(positions.get('FATHER')?.generation).toBe(1);
  expect(positions.get('MOTHER')?.generation).toBe(1);
  expect(positions.get('PROBAND')?.generation).toBe(2);
  expect(positions.get('PARTNER')?.generation).toBe(2);
  expect(positions.get('EMBRYO')?.generation).toBe(3);
  expect(positions.get('FATHER')?.y).toBe(positions.get('MOTHER')?.y);
  expect(positions.get('PROBAND')?.y).toBe(positions.get('PARTNER')?.y);
});

test('draws phenotype badges and active HPO highlights', async () => {
  const rows = [
    { fid: 'F1', iid: 'DAD', pid: '0', mid: '0', sex: '1', phen: '1' },
    { fid: 'F1', iid: 'MOM', pid: '0', mid: '0', sex: '2', phen: '1' },
    { fid: 'F1', iid: 'CHILD', pid: 'DAD', mid: 'MOM', sex: '2', phen: '2' },
  ];

  const result = render(
    <Pedigree
      rows={rows}
      phenotypeSampleIds={['CHILD']}
      highlightedSampleIds={['CHILD']}
    />
  );
  await waitFor(() =>
    expect(
      result.container.querySelector('svg')?.getAttribute('width')
    ).toBeTruthy()
  );

  expect(result.container.querySelector('[data-phenotype-badge="CHILD"]')).toBeTruthy();
  expect(result.container.querySelector('[data-phenotype-highlight="CHILD"]')).toBeTruthy();
});

test('keeps multiple partnerships adjacent and centers half-sibling branches', async () => {
  const rows = [
    { fid: 'F1', iid: 'DAD', pid: '0', mid: '0', sex: '1', phen: '1' },
    { fid: 'F1', iid: 'MOM1', pid: '0', mid: '0', sex: '2', phen: '1' },
    { fid: 'F1', iid: 'MOM2', pid: '0', mid: '0', sex: '2', phen: '1' },
    { fid: 'F1', iid: 'CHILD_A', pid: 'DAD', mid: 'MOM1', sex: '1', phen: '1' },
    { fid: 'F1', iid: 'CHILD_B', pid: 'DAD', mid: 'MOM1', sex: '2', phen: '1' },
    { fid: 'F1', iid: 'CHILD_C', pid: 'DAD', mid: 'MOM2', sex: '1', phen: '1' },
  ];

  const result = render(<Pedigree rows={rows} />);
  await waitFor(() =>
    expect(
      result.container.querySelector('svg')?.getAttribute('width')
    ).toBeTruthy()
  );

  const positions = pedigreePositions(result.container);
  const dad = positions.get('DAD')!;
  const mom1 = positions.get('MOM1')!;
  const mom2 = positions.get('MOM2')!;
  const childA = positions.get('CHILD_A')!;
  const childB = positions.get('CHILD_B')!;
  const childC = positions.get('CHILD_C')!;

  expect(Math.abs(dad.x - mom1.x)).toBeLessThanOrEqual(60);
  expect(Math.abs(dad.x - mom2.x)).toBeLessThanOrEqual(60);
  expect(childA.generation).toBe(1);
  expect(childB.generation).toBe(1);
  expect(childC.generation).toBe(1);

  const firstPartnershipCenter = (dad.x + mom1.x) / 2;
  const secondPartnershipCenter = (dad.x + mom2.x) / 2;
  expect(Math.abs(childA.x - firstPartnershipCenter)).toBeLessThan(90);
  expect(Math.abs(childB.x - firstPartnershipCenter)).toBeLessThan(90);
  expect(Math.abs(childC.x - secondPartnershipCenter)).toBeLessThan(90);
});

test('keeps multi-partner complex pedigrees from overlapping nodes', async () => {
  const rows = [
    { fid: 'test2', iid: 'D1', pid: 'D2', mid: 'D3', sex: '1', phen: '2' },
    { fid: 'test2', iid: 'D2', pid: '0', mid: '0', sex: '1', phen: '1' },
    { fid: 'test2', iid: 'D3', pid: '0', mid: '0', sex: '2', phen: '1' },
    { fid: 'test2', iid: 'D4', pid: 'D1', mid: 'D6', sex: '0', phen: '1' },
    { fid: 'test2', iid: 'D6', pid: '0', mid: '0', sex: '2', phen: '1' },
    { fid: 'test2', iid: 'D7', pid: 'D2', mid: 'D3', sex: '2', phen: '1' },
    { fid: 'test2', iid: 'D8', pid: 'D2', mid: 'D3', sex: '0', phen: '1' },
    { fid: 'test2', iid: 'D9', pid: 'D10', mid: 'D7', sex: '0', phen: '1' },
    { fid: 'test2', iid: 'D10', pid: '0', mid: '0', sex: '1', phen: '1' },
  ];

  const result = render(<Pedigree rows={rows} />);
  await waitFor(() =>
    expect(
      result.container.querySelector('svg')?.getAttribute('width')
    ).toBeTruthy()
  );

  const positions = [...pedigreePositions(result.container).values()];

  for (let i = 0; i < positions.length; i += 1) {
    for (let j = i + 1; j < positions.length; j += 1) {
      const dx = Math.abs(positions[i].x - positions[j].x);
      const dy = Math.abs(positions[i].y - positions[j].y);
      expect(dx >= 24 || dy >= 24).toBe(true);
    }
  }
});

test('marks QC with a ring and a glyph, not by colour alone', async () => {
  const { container } = render(
    <Pedigree
      rows={[...baseRows, { fid: 'F1', iid: 'KID', pid: 'DAD', mid: 'MOM', sex: '0', phen: '1' }]}
      qcStatusBySample={{
        DAD: { status: 'fail', label: 'Sex mismatch: recorded male, genotypes female' },
        MOM: { status: 'pass', label: 'Sex female (matches record)' },
        KID: { status: 'warn', label: 'Mendelian errors above the warning limit' },
      }}
    />
  );
  await svgWidth(container);

  const node = (id: string) => container.querySelector(`[data-pedigree-node="${id}"]`);
  // Father (a square): a thick square ring and ✕; the tooltip gives the reason.
  const dad = node('DAD');
  expect(dad?.getAttribute('data-qc-status')).toBe('fail');
  const dadRing = dad?.querySelector('[data-qc-ring]');
  expect(dadRing?.tagName).toBe('rect');
  expect(dadRing?.getAttribute('stroke')).toBe('#dc2626');
  expect(dadRing?.getAttribute('stroke-width')).toBe('3');
  expect(dad?.querySelector('[data-qc-glyph] text')?.textContent).toBe('✕');
  expect(dad?.querySelector('title')?.textContent).toMatch(/Sex mismatch/);

  // Mother (a circle): a thin solid ring and ✓.
  const momRing = node('MOM')?.querySelector('[data-qc-ring]');
  expect(momRing?.tagName).toBe('circle');
  expect(momRing?.getAttribute('stroke')).toBe('#16a34a');
  expect(momRing?.getAttribute('stroke-dasharray')).toBeNull();
  expect(node('MOM')?.querySelector('[data-qc-glyph] text')?.textContent).toBe('✓');

  // Child of unknown sex (a diamond): a dashed ring and !, so warn is not told from
  // pass by amber versus green alone.
  const kidRing = node('KID')?.querySelector('[data-qc-ring]');
  expect(kidRing?.tagName).toBe('path');
  expect(kidRing?.getAttribute('stroke-dasharray')).toBe('4 3');
  expect(node('KID')?.querySelector('[data-qc-glyph] text')?.textContent).toBe('!');

  // The symbols themselves keep the default outline.
  expect(dad?.querySelector('rect:not([data-qc-ring])')?.getAttribute('stroke')).toBe('black');
});

test('a QC verdict leaves the affected fill and the carrier-type colour alone', async () => {
  const { container } = render(
    <Pedigree
      rows={[
        { fid: 'F1', iid: 'DAD', pid: '0', mid: '0', sex: '1', phen: '2' },
        { fid: 'F1', iid: 'MOM', pid: '0', mid: '0', sex: '2', phen: '1' },
      ]}
      members={[
        { sample_id: 'DAD', role: 'father', affected: true },
        { sample_id: 'MOM', role: 'mother', carrier_status: 'carrier', carrier_type: 'obligate' },
      ]}
      qcStatusBySample={{ DAD: { status: 'pass' }, MOM: { status: 'fail' } }}
    />
  );
  await svgWidth(container);

  // The QC colour fills neither the affected square nor the carrier half-circle.
  const dad = container.querySelector('[data-pedigree-node="DAD"]');
  expect(dad?.querySelector('rect:not([data-qc-ring])')?.getAttribute('fill')).toBe('black');
  const mom = container.querySelector('[data-pedigree-node="MOM"]');
  const halfFill = Array.from(mom?.querySelectorAll('path') ?? []).find(
    (path) => !path.hasAttribute('data-qc-ring'),
  );
  expect(halfFill?.getAttribute('fill')).toBe('#2563eb'); // obligate carrier
  // The carrier type is named, not left to the half-fill's colour.
  expect(mom?.querySelector('title')?.textContent).toBe('QC: fail · Carrier (obligate)');
});

// `role="img"` hides the per-symbol tooltips from assistive technology, so the
// pedigree's accessible name has to carry what its symbols draw.
test('is a named image that carries what the symbols draw', async () => {
  const { container } = render(
    <Pedigree
      rows={[
        { fid: 'F1', iid: 'DAD', pid: '0', mid: '0', sex: '1', phen: '1' },
        { fid: 'F1', iid: 'MOM', pid: '0', mid: '0', sex: '2', phen: '1' },
        { fid: 'F1', iid: 'KID1', pid: 'DAD', mid: 'MOM', sex: '1', phen: '2' },
        { fid: 'F1', iid: 'KID2', pid: 'DAD', mid: 'MOM', sex: '2', phen: '1' },
      ]}
      members={[
        { sample_id: 'MOM', carrier_status: 'carrier', carrier_type: 'obligate' },
        // Drawn affected, without the carrier half-fill, so counted once: as affected.
        { sample_id: 'KID1', carrier_status: 'carrier', affected: true },
      ]}
      relationships={[
        {
          relationship_type: 'couple',
          sample_id_a: 'DAD',
          sample_id_b: 'MOM',
          metadata: { consanguineous: true },
        },
      ]}
      phenotypeSampleIds={['KID1']}
      qcStatusBySample={{ DAD: { status: 'fail' }, KID2: { status: 'warn' }, MOM: { status: 'pass' } }}
    />
  );
  await svgWidth(container);

  expect(
    screen.getByRole('img', {
      name:
        'Pedigree: 4 members in 2 generations, 1 affected, 1 carrier, 1 consanguineous couple, ' +
        '1 with HPO phenotypes; QC: 1 fail, 1 warn, 1 pass',
    })
  ).toBeInTheDocument();
});

test('names a pedigree without QC or members for what it is', () => {
  const { unmount } = render(<Pedigree rows={baseRows} />);
  expect(
    screen.getByRole('img', { name: 'Pedigree: 2 members in 1 generation, 0 affected' })
  ).toBeInTheDocument();
  unmount();

  render(<Pedigree rows={[]} />);
  expect(screen.getByRole('img', { name: 'Pedigree: no members' })).toBeInTheDocument();
});

const pgtRows = [
  ...baseRows,
  { fid: 'F1', iid: 'EMB1', pid: 'DAD', mid: 'MOM', sex: '0', phen: '0' },
  { fid: 'F1', iid: 'EMB2', pid: 'DAD', mid: 'MOM', sex: '0', phen: '0' },
  { fid: 'F1', iid: 'INDEX1', pid: '0', mid: '0', sex: '2', phen: '2' },
];

const relativeLink = (anchor: string, member: string) => ({
  relationship_type: 'relative' as const,
  sample_id_a: anchor,
  sample_id_b: member,
  role_a: 'relative',
  role_b: 'relative',
});

test('draws a relative of unknown degree beside its parent, linked by a dotted arc with a question mark', async () => {
  const { container } = render(
    <Pedigree rows={pgtRows} relationships={[relativeLink('MOM', 'INDEX1')]} />
  );

  await waitFor(() =>
    expect(container.querySelector('[data-pedigree-relative="MOM|INDEX1"]')).not.toBeNull()
  );
  const arc = container.querySelector('[data-pedigree-relative="MOM|INDEX1"]')!;
  // Dotted, unlike the solid couple line and the dashed couple line across generations.
  expect(arc.getAttribute('stroke-dasharray')).toBe('0.1 4');
  const degree = container.querySelector('[data-pedigree-relative-degree="MOM|INDEX1"]')!;
  expect(degree.textContent).toContain('?');
  expect(degree.querySelector('title')?.textContent).toBe(
    'INDEX1 is related through MOM, by an unknown degree'
  );

  const positions = pedigreePositions(container);
  // In the mother's generation, to her right, and the couple still over the embryos.
  expect(positions.get('INDEX1')?.generation).toBe(positions.get('MOM')?.generation);
  expect(positions.get('INDEX1')!.x).toBeGreaterThan(positions.get('MOM')!.x);
  const coupleCenter = (positions.get('DAD')!.x + positions.get('MOM')!.x) / 2;
  const embryoCenter = (positions.get('EMB1')!.x + positions.get('EMB2')!.x) / 2;
  expect(Math.abs(coupleCenter - embryoCenter)).toBeLessThan(0.5);
  expect(screen.getByRole('img').getAttribute('aria-label')).toContain(
    '1 member related by an unknown degree (dotted)'
  );
});

test('puts a relative of the father on his side, and one of both parents on the right', async () => {
  const fatherSide = render(
    <Pedigree rows={pgtRows} relationships={[relativeLink('DAD', 'INDEX1')]} />
  );
  await waitFor(() =>
    expect(fatherSide.container.querySelector('[data-pedigree-relative="DAD|INDEX1"]')).not.toBeNull()
  );
  let positions = pedigreePositions(fatherSide.container);
  expect(positions.get('INDEX1')!.x).toBeLessThan(positions.get('DAD')!.x);
  fatherSide.unmount();

  const bothSides = render(
    <Pedigree
      rows={pgtRows}
      relationships={[relativeLink('DAD', 'INDEX1'), relativeLink('MOM', 'INDEX1')]}
    />
  );
  await waitFor(() =>
    expect(bothSides.container.querySelectorAll('[data-pedigree-relative]')).toHaveLength(2)
  );
  positions = pedigreePositions(bothSides.container);
  expect(positions.get('INDEX1')!.x).toBeGreaterThan(positions.get('MOM')!.x);
  expect(bothSides.container.querySelectorAll('[data-pedigree-relative-degree]')).toHaveLength(2);
});

// Each sample's label as drawn: its text and size, centred under its symbol.
test('draws two samples of one person as one symbol labelled with both', async () => {
  const rows = [
    ...baseRows,
    { fid: 'F1', iid: 'FETUS', pid: 'DAD', mid: 'MOM', sex: '0', phen: '0' },
    { fid: 'F1', iid: 'MOM2', pid: '0', mid: '0', sex: '2', phen: '1' },
  ];
  const { container } = render(
    <Pedigree
      rows={rows}
      relationships={[
        { relationship_type: 'same_individual', sample_id_a: 'MOM2', sample_id_b: 'MOM' },
      ]}
      qcStatusBySample={{ MOM: { status: 'pass' }, MOM2: { status: 'fail', label: 'Second plasma failed' } }}
    />
  );

  await waitFor(() => expect(container.querySelector('[data-pedigree-node="MOM"]')).not.toBeNull());
  // The mother, who has the fetus, carries the symbol; her second sample is named on it.
  expect(container.querySelector('[data-pedigree-node="MOM2"]')).toBeNull();
  expect(container.querySelector('[data-pedigree-label="MOM"]')?.textContent).toBe('MOM / MOM2');
  // The worst QC of the person's samples.
  expect(container.querySelector('[data-pedigree-node="MOM"]')?.getAttribute('data-qc-status')).toBe('fail');
  expect(
    screen.getByRole('img', {
      name: 'Pedigree: 3 members in 2 generations, 1 member drawn with several samples, 0 affected; QC: 1 fail',
    })
  ).toBeInTheDocument();
});

test('draws a person of two samples with what either sample records', async () => {
  // The mother's own sample records no sex and no status; her second sample does.
  const { container } = render(
    <Pedigree
      rows={[
        { fid: 'F1', iid: 'DAD', pid: '0', mid: '0', sex: '1', phen: '1' },
        { fid: 'F1', iid: 'MOM', pid: '0', mid: '0', sex: '0', phen: '0' },
        { fid: 'F1', iid: 'FETUS', pid: 'DAD', mid: 'MOM', sex: '0', phen: '0' },
        { fid: 'F1', iid: 'MOM2', pid: '0', mid: '0', sex: '2', phen: '2' },
      ]}
      members={[
        { sample_id: 'MOM', sex: 'und', clinical_status: 'unknown' },
        { sample_id: 'MOM2', sex: 'female', clinical_status: 'affected' },
      ]}
      relationships={[{ relationship_type: 'same_individual', sample_id_a: 'MOM', sample_id_b: 'MOM2' }]}
    />
  );
  await waitFor(() => expect(container.querySelector('[data-pedigree-node="MOM"]')).not.toBeNull());

  const mom = container.querySelector('[data-pedigree-node="MOM"]');
  expect(container.querySelector('[data-pedigree-label="MOM"]')?.textContent).toBe('MOM / MOM2');
  // A circle (female), filled (affected): not the diamond and white fill of MOM's own row.
  expect(mom?.querySelector('circle')?.getAttribute('fill')).toBe('black');
  expect(screen.getByRole('img', { name: /1 member drawn with several samples, 1 affected/ })).toBeInTheDocument();
});

test('draws the carrier status of either sample of a person', async () => {
  const { container } = render(
    <Pedigree
      rows={[
        ...baseRows,
        { fid: 'F1', iid: 'FETUS', pid: 'DAD', mid: 'MOM', sex: '0', phen: '0' },
        { fid: 'F1', iid: 'MOM2', pid: '0', mid: '0', sex: '2', phen: '1' },
      ]}
      members={[
        { sample_id: 'MOM', carrier_status: 'unknown' },
        { sample_id: 'MOM2', carrier_status: 'carrier', carrier_type: 'obligate' },
      ]}
      relationships={[{ relationship_type: 'same_individual', sample_id_a: 'MOM2', sample_id_b: 'MOM' }]}
    />
  );
  await waitFor(() => expect(container.querySelector('[data-pedigree-node="MOM"]')).not.toBeNull());

  const mom = container.querySelector('[data-pedigree-node="MOM"]');
  const halfFill = Array.from(mom?.querySelectorAll('path') ?? []).find((path) => !path.hasAttribute('data-qc-ring'));
  expect(halfFill?.getAttribute('fill')).toBe('#2563eb');
  expect(mom?.querySelector('title')?.textContent).toBe('Carrier (obligate)');
});

test("names each sample's tissue in the tooltip of the person it is a sample of", async () => {
  const { container } = render(
    <Pedigree
      rows={[{ fid: 'F1', iid: 'PROBAND', pid: '0', mid: '0', sex: '2', phen: '2' }, { fid: 'F1', iid: 'PROBAND_M', pid: '0', mid: '0', sex: '2', phen: '0' }]}
      members={[
        { sample_id: 'PROBAND', tissue: 'blood' },
        { sample_id: 'PROBAND_M', tissue: 'muscle' },
      ]}
      relationships={[{ relationship_type: 'same_individual', sample_id_a: 'PROBAND', sample_id_b: 'PROBAND_M' }]}
      qcStatusBySample={{ PROBAND_M: { status: 'warn', label: 'Low depth' } }}
    />
  );
  await waitFor(() => expect(container.querySelector('[data-pedigree-node="PROBAND"]')).not.toBeNull());

  expect(container.querySelector('[data-pedigree-node="PROBAND"] title')?.textContent).toBe(
    'PROBAND: blood, PROBAND_M: muscle · Low depth'
  );
});

const labelExtents = (container: HTMLElement) => {
  const positions = pedigreePositions(container);
  return [...container.querySelectorAll('[data-pedigree-label]')].map((label) => {
    const sampleId = label.getAttribute('data-pedigree-label')!;
    const { x, y } = positions.get(sampleId)!;
    const half = estimateLabelWidth(label.textContent || '', Number(label.getAttribute('font-size'))) / 2;
    return { sampleId, left: x - half, right: x + half, y };
  });
};

test('spaces the symbols so that long sample IDs never run into each other', async () => {
  const rows = [
    { fid: 'F1', iid: 'FATHER_NIPT', pid: '0', mid: '0', sex: '1', phen: '1' },
    { fid: 'F1', iid: 'CFDNA_NIPT', pid: '0', mid: '0', sex: '2', phen: '1' },
    ...['EMBRYO_DAY5_BIOPSY_01', 'EMBRYO_DAY5_BIOPSY_02', 'EMBRYO3'].map((iid) => ({
      fid: 'F1',
      iid,
      pid: 'FATHER_NIPT',
      mid: 'CFDNA_NIPT',
      sex: '0',
      phen: '1',
    })),
    // Longer than the drawing's side padding: kept whole at the edge.
    {
      fid: 'F1',
      iid: 'SYNTHETIC_cfDNA_plasma_rerun_lane_3_sequencing_batch',
      pid: 'FATHER_NIPT',
      mid: 'CFDNA_NIPT',
      sex: '2',
      phen: '2',
    },
  ];
  const members = rows
    .filter((row) => row.iid.startsWith('EMBRYO'))
    .map((row) => ({ sample_id: row.iid, role: 'embryo' }));

  const { container } = render(<Pedigree rows={rows} members={members} />);
  const width = await svgWidth(container);
  const labels = labelExtents(container);
  expect(labels).toHaveLength(rows.length);

  // The couple's labels clear each other, as do the children's in their row.
  for (let i = 0; i < labels.length; i += 1) {
    for (let j = i + 1; j < labels.length; j += 1) {
      const [a, b] = [labels[i], labels[j]];
      if (a.y !== b.y) continue;
      expect(a.right <= b.left || b.right <= a.left, `${a.sampleId} overlaps ${b.sampleId}`).toBe(true);
    }
  }
  labels.forEach((label) => {
    expect(label.left, label.sampleId).toBeGreaterThanOrEqual(0);
    expect(label.right, label.sampleId).toBeLessThanOrEqual(width);
  });
});


test('marks each fetus of a pregnancy with a P, the twins of one pregnancy each', async () => {
  // Two pregnancies of one woman (the owner's decision of 2026-11-21): a fetus is a member of its
  // own role, drawn with the pedigree nomenclature's P for a pregnancy.
  const rows = [
    { fid: 'F1', iid: 'FATHER1', pid: '0', mid: '0', sex: '1', phen: '1' },
    { fid: 'F1', iid: 'CFDNA1', pid: '0', mid: '0', sex: '2', phen: '1' },
    { fid: 'F1', iid: 'FETUS1', pid: 'FATHER1', mid: 'CFDNA1', sex: '0', phen: '0' },
    { fid: 'F1', iid: 'TWIN1', pid: 'FATHER1', mid: 'CFDNA1', sex: '0', phen: '0' },
    { fid: 'F1', iid: 'TWIN2', pid: 'FATHER1', mid: 'CFDNA1', sex: '0', phen: '0' },
  ];
  const members = [
    { sample_id: 'FATHER1', role: 'father' },
    { sample_id: 'CFDNA1', role: 'mother' },
    { sample_id: 'FETUS1', role: 'fetus' },
    { sample_id: 'TWIN1', role: 'fetus' },
    { sample_id: 'TWIN2', role: 'fetus' },
  ];

  const result = render(<Pedigree rows={rows} members={members} />);
  await waitFor(() => expect(result.container.querySelector('svg')?.getAttribute('width')).toBeTruthy());

  const marked = [...result.container.querySelectorAll('[data-fetus]')].map((node) => node.getAttribute('data-fetus'));
  expect(marked.sort()).toEqual(['FETUS1', 'TWIN1', 'TWIN2']);
  expect(result.container.querySelector('[data-fetus="FETUS1"]')?.textContent).toBe('P');
  expect(result.container.querySelector('[data-fetus="CFDNA1"]')).toBeNull();
});

test('marks the proband with an arrow and a P, apart from the HPO badge', async () => {
  // The pedigree nomenclature's proband arrow; the red badge says only that a member has HPO terms.
  const rows = [
    ...baseRows,
    { fid: 'F1', iid: 'PROBAND', pid: 'DAD', mid: 'MOM', sex: '1', phen: '2' },
    { fid: 'F1', iid: 'SIB', pid: 'DAD', mid: 'MOM', sex: '2', phen: '1' },
  ];
  const members = [
    { sample_id: 'DAD', role: 'father' },
    { sample_id: 'MOM', role: 'mother' },
    { sample_id: 'PROBAND', role: 'proband', affected: true },
    { sample_id: 'SIB', role: 'sibling' },
  ];

  const result = render(<Pedigree rows={rows} members={members} phenotypeSampleIds={['PROBAND', 'MOM']} />);
  await waitFor(() => expect(result.container.querySelector('svg')?.getAttribute('width')).toBeTruthy());

  const arrows = [...result.container.querySelectorAll('[data-proband-arrow]')];
  expect(arrows.map((node) => node.getAttribute('data-proband-arrow'))).toEqual(['PROBAND']);
  expect(arrows[0].querySelector('text')?.textContent).toBe('P');
  expect(arrows[0].querySelector('title')?.textContent).toBe('Proband');
  // The HPO badge stays its own mark, on every member with HPO terms.
  const badges = [...result.container.querySelectorAll('[data-phenotype-badge]')].map((node) =>
    node.getAttribute('data-phenotype-badge'),
  );
  expect(badges.sort()).toEqual(['MOM', 'PROBAND']);
  expect(screen.getByRole('img').getAttribute('aria-label')).toContain('proband PROBAND (arrow)');
});
