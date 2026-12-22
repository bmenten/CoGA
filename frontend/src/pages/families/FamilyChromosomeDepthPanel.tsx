import React from 'react';
import { useQuery } from '@tanstack/react-query';

import InfoTip from '../../components/InfoTip';
import SexChromosomeDepthPlot from '../../components/visualizations/SexChromosomeDepthPlot';
import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { FamilyChromosomeDepthOut, SampleChromosomeDepthOut } from '../../lib/apiSchema.generated';
import type { ApiFamilyRecord } from '../../lib/apiTypes';
import { getErrorMessage } from '../../lib/errorMessage';
import { analysisLabel } from '../../lib/familyAnalyses';

const CHROMOSOMES = [...Array.from({ length: 22 }, (_, index) => String(index + 1)), 'X', 'Y'];

// The two ends of the colour scale, less and more than two copies; its middle is the page itself.
const LESS = '37, 99, 235';
const MORE = '194, 65, 12';
// One copy less or more than two moves the ratio by a half: the strongest colour.
const ONE_COPY = 0.5;

/** The background of a ratio: none at 1, stronger the further from it. */
const ratioColor = (ratio: number): string =>
  `rgba(${ratio < 1 ? LESS : MORE}, ${(Math.min(Math.abs(ratio - 1) / ONE_COPY, 1) * 0.45).toFixed(3)})`;

/** The sample, with its analysis when the family's genomes were read in more than one. */
const rowLabel = (row: SampleChromosomeDepthOut, analyses: number): string =>
  analyses > 1 ? `${row.sample_id} (${analysisLabel(row.analysis) ?? row.analysis})` : row.sample_id;

const ratioOf = (row: SampleChromosomeDepthOut, chromosome: string) =>
  row.chromosomes.find((depth) => depth.chromosome === chromosome);

const DepthTable: React.FC<{ rows: SampleChromosomeDepthOut[]; analyses: number }> = ({ rows, analyses }) => (
  <div className="data-table-shell overflow-x-auto">
    <table className="depth-table" aria-label="Depth per chromosome, relative to the sample’s autosomes">
      <thead>
        <tr>
          <th scope="col">Sample</th>
          <th scope="col">Autosomes</th>
          {CHROMOSOMES.map((chromosome) => (
            <th key={chromosome} scope="col">
              {chromosome}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={`${row.sample_id}|${row.analysis}`}>
            <th scope="row">{rowLabel(row, analyses)}</th>
            <td>{row.autosome_depth.toFixed(1)}×</td>
            {CHROMOSOMES.map((chromosome) => {
              const depth = ratioOf(row, chromosome);
              return depth ? (
                <td key={chromosome} style={{ background: ratioColor(depth.ratio) }}>
                  <InfoTip label={`${rowLabel(row, analyses)}, chromosome ${chromosome}: mean depth ${depth.mean_depth.toFixed(1)}×`}>
                    {depth.ratio.toFixed(2)}
                  </InfoTip>
                </td>
              ) : (
                <td key={chromosome}>–</td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  </div>
);

const SEX_SYMBOLS = [
  { sex: 'male', symbol: '□' },
  { sex: 'female', symbol: '○' },
  { sex: 'unknown', symbol: '◇' },
];

/**
 * The depth of each chromosome of the family's genomes, read against the sample's own autosomes: a
 * section of its Sample QC that no check judges and no signed record holds. It draws nothing for a
 * family without a whole genome's sequencing QC.
 */
const FamilyChromosomeDepthPanel: React.FC<{ familyId: string; members: ApiFamilyRecord['members'] }> = ({
  familyId,
  members,
}) => {
  const { data, isError, error, refetch } = useQuery({
    queryKey: ['family', familyId, 'chromosome-depth'],
    queryFn: async () =>
      (await api.get<FamilyChromosomeDepthOut>(apiPath`/families/${familyId}/qc/chromosome-depth`)).data,
  });
  if (isError) {
    return (
      <section className="surface-card space-y-2">
        <h2 className="section-title">Depth per chromosome</h2>
        <div role="alert" className="status-note status-note--error">
          {getErrorMessage(error, 'Could not load the depth per chromosome.')}{' '}
          <button type="button" className="button-secondary" onClick={() => void refetch()}>
            Retry
          </button>
        </div>
      </section>
    );
  }
  if (!data?.samples.length) return null;

  const analyses = new Set(data.samples.map((row) => row.analysis)).size;
  const sexOf = new Map(members.map((member) => [member.sample_id, member.sex]));
  const points = data.samples.flatMap((row) => {
    const x = ratioOf(row, 'X');
    const y = ratioOf(row, 'Y');
    if (!x || !y) return [];
    const recorded = sexOf.get(row.sample_id);
    return [
      {
        key: `${row.sample_id}|${row.analysis}`,
        label: rowLabel(row, analyses),
        x: x.ratio,
        y: y.ratio,
        recordedSex: recorded === 'male' || recorded === 'female' ? recorded : ('unknown' as const),
      },
    ];
  });

  return (
    <section className="surface-card space-y-3">
      <h2 className="section-title">Depth per chromosome</h2>
      <p className="table-subtle">
        The mean depth of each chromosome over the median of the sample’s autosomes: about 1 for two copies, 1.5 for
        three, 0.5 for one. Y reads lower than its copies, because no read maps to a large part of it. No check judges
        these values and the signed record does not hold them: a chromosome that stands out is for the supervisor and
        the lab director to weigh.
      </p>
      <DepthTable rows={data.samples} analyses={analyses} />
      {points.length ? (
        <div className="depth-plot-frame">
          <SexChromosomeDepthPlot points={points} />
          <ul className="qc-matrix-legend" aria-label="Recorded sex">
            {SEX_SYMBOLS.map(({ sex, symbol }) => (
              <li key={sex}>
                <span aria-hidden="true">{symbol}</span> recorded {sex}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
};

export default FamilyChromosomeDepthPanel;
