import React from 'react';
import type { PgtAnalysisOut } from '../../lib/apiSchema.generated';
import {
  CHROMOSOMES_LABEL,
  CONCLUSION_BESIDE_CALLS,
  concludedBy,
  describeConclusion,
  describeResult,
  noAbnormalitySeenLimits,
} from './pgtConclusionWording';
import { describeCombinedCall } from './signedPgtWording';

/**
 * What the analyst concluded of each embryo, as the record froze it: a row per embryo with its genetic
 * result, its chromosomes, the note and who concluded, beside who signed. One made of an earlier result than
 * the record holds does not stand in those columns: it is told beside CoGA's call in the record. CoGA's own
 * calls follow the table.
 */
const SignedEmbryoConclusions: React.FC<{ analysis: PgtAnalysisOut; version: number; signedBy: string }> = ({
  analysis,
  version,
  signedBy,
}) => {
  const nothingSeen = analysis.combined
    .filter(({ conclusion }) => conclusion?.chromosomes === 'no_abnormality_seen')
    .map(({ sample }) => sample);
  return (
    <>
      <h4 className="report-subheading">Conclusions</h4>
      <p className="report-paragraph">
        What the analyst concluded of each embryo. {CONCLUSION_BESIDE_CALLS} Version {version} was signed out by{' '}
        <strong>{signedBy}</strong>.
      </p>
      <div className="data-table-shell data-table-shell--fit overflow-x-auto">
        <table className="analysis-table embryo-results-table" aria-label="Conclusion per embryo">
          <thead>
            <tr>
              <th scope="col">Embryo</th>
              <th scope="col">Genetic result</th>
              <th scope="col">Chromosomes</th>
              <th scope="col">Note</th>
              <th scope="col">Concluded by</th>
            </tr>
          </thead>
          <tbody>
            {analysis.combined.map((embryo) => {
              const { sample, conclusion } = embryo;
              const alsoSigned = conclusion?.updated_by === signedBy ? ', who also signed' : '';
              return (
                <tr key={sample}>
                  <th scope="row">{sample}</th>
                  {conclusion?.current ? (
                    <>
                      <td>
                        {conclusion.results.map((concluded) => (
                          <div key={concluded.position}>
                            {concluded.label}: <strong>{describeResult(concluded, true)}</strong>
                          </div>
                        ))}
                      </td>
                      <td>{CHROMOSOMES_LABEL[conclusion.chromosomes]}</td>
                      <td>{conclusion.note}</td>
                      <td>
                        {concludedBy(conclusion)}
                        {alsoSigned}
                      </td>
                    </>
                  ) : conclusion ? (
                    <td colSpan={4}>
                      ⚠ Made of an earlier result than this record holds, so it does not stand. CoGA’s combined call in
                      this record: <strong>{describeCombinedCall(embryo, analysis.indications)}</strong>. Concluded
                      earlier: {describeConclusion(conclusion)}
                      {alsoSigned}
                    </td>
                  ) : (
                    <td colSpan={4}>No conclusion was recorded for this embryo.</td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {nothingSeen.length ? (
        <p className="report-paragraph">{noAbnormalitySeenLimits(analysis.copy_number, nothingSeen)}</p>
      ) : null}
    </>
  );
};

export default SignedEmbryoConclusions;
