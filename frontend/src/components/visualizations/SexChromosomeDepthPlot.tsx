import React, { useId } from 'react';
import { scaleLinear } from 'd3';

export interface SexChromosomeDepthPoint {
  key: string;
  /** The sample, with its analysis when it was read in more than one. */
  label: string;
  /** The depth of X and of Y against the sample's autosomes. */
  x: number;
  y: number;
  recordedSex: 'male' | 'female' | 'unknown';
}

// Drawn at its own size (smaller only on a narrow screen), so its text keeps the page's sizes.
const WIDTH = 420;
const HEIGHT = 260;
const MARGIN = { left: 48, right: 16, top: 24, bottom: 42 };
// One and two copies of X against the autosomes' two.
const X_COPIES = [
  { ratio: 0.5, label: 'one X' },
  { ratio: 1, label: 'two X' },
];
// Two labels closer than this are drawn under each other.
const LABEL_WIDTH = 110;
const LABEL_HEIGHT = 12;
// The pedigree's symbols, by the sex on record.
const SYMBOLS: Record<SexChromosomeDepthPoint['recordedSex'], string> = {
  male: 'M-4.5,-4.5H4.5V4.5H-4.5Z',
  female: 'M-5,0A5,5 0 1 0 5,0A5,5 0 1 0 -5,0Z',
  unknown: 'M0,-6L6,0L0,6L-6,0Z',
};

/** Where each label goes: beside its point, moved down past the labels it would cover. */
const labelPositions = (points: { px: number; py: number }[]): number[] => {
  const placed: { px: number; ly: number }[] = [];
  const rows = points.map(() => 0);
  [...points.keys()]
    .sort((a, b) => points[a].py - points[b].py)
    .forEach((index) => {
      const { px, py } = points[index];
      let ly = py;
      placed.forEach((other) => {
        if (Math.abs(other.px - px) < LABEL_WIDTH && ly - other.ly < LABEL_HEIGHT) ly = other.ly + LABEL_HEIGHT;
      });
      placed.push({ px, ly });
      rows[index] = ly;
    });
  return rows;
};

/**
 * The depth of X against that of Y, one symbol per sample, each against the sample's own
 * autosomes. It draws no expected cluster and no verdict: how low one Y reads depends on how much
 * of it the reads map to.
 */
const SexChromosomeDepthPlot: React.FC<{ points: SexChromosomeDepthPoint[] }> = ({ points }) => {
  const id = useId();
  const top = (values: number[], least: number) => Math.max(least, ...values.map((value) => value * 1.1));
  const x = scaleLinear()
    .domain([0, top(points.map((point) => point.x), 1.25)])
    .range([MARGIN.left, WIDTH - MARGIN.right]);
  const y = scaleLinear()
    .domain([0, top(points.map((point) => point.y), 0.5)])
    .range([HEIGHT - MARGIN.bottom, MARGIN.top]);
  const drawn = points.map((point) => ({ ...point, px: x(point.x), py: y(point.y) }));
  const labels = labelPositions(drawn);
  return (
    <svg
      width={WIDTH}
      height={HEIGHT}
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      role="img"
      aria-labelledby={`${id}-title`}
      className="depth-plot"
    >
      <title id={`${id}-title`}>
        Depth of chromosome X against chromosome Y, each relative to the sample’s autosomes
      </title>
      {y.ticks(5).map((tick) => (
        <g key={tick}>
          <line className="depth-plot-grid" x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(tick)} y2={y(tick)} />
          <text x={MARGIN.left - 6} y={y(tick)} dy="0.32em" textAnchor="end">
            {tick}
          </text>
        </g>
      ))}
      {X_COPIES.map(({ ratio, label }) => (
        <g key={ratio}>
          <line
            className="depth-plot-guide"
            x1={x(ratio)}
            x2={x(ratio)}
            y1={MARGIN.top}
            y2={HEIGHT - MARGIN.bottom}
          />
          <text x={x(ratio)} y={MARGIN.top - 8} textAnchor="middle">
            {label}
          </text>
        </g>
      ))}
      {x.ticks(6).map((tick) => (
        <text key={tick} x={x(tick)} y={HEIGHT - MARGIN.bottom + 14} textAnchor="middle">
          {tick}
        </text>
      ))}
      <text className="depth-plot-axis" x={(MARGIN.left + WIDTH - MARGIN.right) / 2} y={HEIGHT - 8} textAnchor="middle">
        X / autosomes
      </text>
      <text
        className="depth-plot-axis"
        transform={`translate(12 ${(MARGIN.top + HEIGHT - MARGIN.bottom) / 2}) rotate(-90)`}
        textAnchor="middle"
      >
        Y / autosomes
      </text>
      {drawn.map((point, index) => (
        <g key={point.key} className="depth-plot-point">
          <title>{`${point.label}: X ${point.x.toFixed(2)}, Y ${point.y.toFixed(2)} of the autosomes; recorded sex ${point.recordedSex}`}</title>
          <path d={SYMBOLS[point.recordedSex]} transform={`translate(${point.px} ${point.py})`} />
          <text
            className="depth-plot-label"
            // On the side with room for it.
            x={point.px + (point.px > WIDTH - LABEL_WIDTH ? -9 : 9)}
            y={labels[index]}
            dy="0.32em"
            textAnchor={point.px > WIDTH - LABEL_WIDTH ? 'end' : 'start'}
          >
            {point.label}
          </text>
        </g>
      ))}
    </svg>
  );
};

export default SexChromosomeDepthPlot;
