import React from 'react';
import { QC_STATUS_LABEL } from '../../lib/qcStatus';
import { SampleTissue, type MitoFamilySample } from './mitoGenotypes';
import { formatDepth, formatPercent } from './mitoVariantFormat';

const SEX_SYMBOL: Record<string, string> = { male: '♂', female: '♀' };

// One sample in the family's mtDNA summary: one compact row, its QC verdict and notes on it.
export const SampleSummaryRow: React.FC<{ sample: MitoFamilySample }> = ({ sample }) => {
  const sex = (sample.sex || '').toLowerCase();
  return (
    <tr className={`family-mtdna-summary-row family-mtdna-summary-row--${sample.qc.status}`}>
      <td>
        <span className="variant-card-gtline-sample">
          <span
            className={`variant-card-gtline-sex variant-card-gtline-sex--${SEX_SYMBOL[sex] ? sex : 'und'}`}
            title={sample.sex || 'unknown sex'}
          >
            {SEX_SYMBOL[sex] ?? '⚥'}
          </span>
          {sample.sample_id}
        </span>
      </td>
      <td className="table-subtle">{sample.role || 'relative'}</td>
      <td className="table-subtle">
        <SampleTissue sample={sample} />
      </td>
      <td>{sample.haplogroup || 'n/a'}</td>
      <td className="family-mtdna-summary-num">{formatDepth(sample.coverage.mean_depth)}</td>
      <td className="family-mtdna-summary-num">{formatPercent(sample.coverage.breadth, 0)}</td>
      <td className="family-mtdna-summary-num">
        {sample.qc.contamination != null ? formatPercent(sample.qc.contamination, 2) : '—'}
      </td>
      <td>
        <span className={`table-chip family-mtdna-qc-chip family-mtdna-qc-chip--${sample.qc.status}`}>
          {QC_STATUS_LABEL[sample.qc.status]}
        </span>
      </td>
      <td className="family-mtdna-qc-notes">{sample.qc.notes.slice(0, 2).join(' · ')}</td>
    </tr>
  );
};
