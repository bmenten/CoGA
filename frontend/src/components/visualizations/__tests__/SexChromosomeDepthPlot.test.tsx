import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import SexChromosomeDepthPlot, { type SexChromosomeDepthPoint } from '../SexChromosomeDepthPlot';

const point = (label: string, x: number, y: number): SexChromosomeDepthPoint => ({
  key: label,
  label,
  x,
  y,
  recordedSex: 'female',
});

const labels = (container: HTMLElement) =>
  [...container.querySelectorAll('.depth-plot-label')].map((label) => ({
    text: label.textContent,
    x: Number(label.getAttribute('x')),
    y: Number(label.getAttribute('y')),
    anchor: label.getAttribute('text-anchor'),
  }));

describe('SexChromosomeDepthPlot', () => {
  it('puts the labels of samples at the same place under each other', () => {
    const { container } = render(
      <SexChromosomeDepthPlot points={[point('MOTHER', 1, 0), point('PROBAND', 1.01, 0), point('SIB', 0.2, 0)]} />,
    );
    const [mother, proband, sib] = labels(container);
    expect(Math.abs(mother.y - proband.y)).toBeGreaterThanOrEqual(12);
    // One far from them keeps its own height.
    expect(sib.y).toBe(mother.y);
  });

  it('widens its axes to a sample beyond them, whose label is drawn towards the middle', () => {
    const { container } = render(<SexChromosomeDepthPlot points={[point('PROBAND', 1.6, 0.9)]} />);
    const [label] = labels(container);
    expect(label.anchor).toBe('end');
    expect(label.x).toBeLessThan(420);
    expect(label.y).toBeGreaterThan(0);
  });
});
