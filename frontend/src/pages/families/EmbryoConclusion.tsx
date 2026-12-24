import React from 'react';
import InfoTip from '../../components/InfoTip';
import type { PgtEmbryoConclusionOut } from '../../lib/apiSchema.generated';
import { CHROMOSOMES_LABEL, concludedBy, describeConclusion, describeResults } from './pgtConclusionWording';

/**
 * What the analyst concluded of an embryo, in its row of the embryo results: the genetic result, the
 * chromosomes, the note and by whom. One made of an earlier result says so and is not shown as standing: its
 * words are in the tip. `onConclude` opens the dialog; without it the cell is read only.
 */
const EmbryoConclusion: React.FC<{
  sample: string;
  conclusion: PgtEmbryoConclusionOut | null;
  onConclude: (() => void) | null;
}> = ({ sample, conclusion, onConclude }) => (
  <div className="embryo-conclusion">
    {conclusion?.current ? (
      <>
        {describeResults(conclusion).map((result) => (
          <strong key={result}>{result}</strong>
        ))}
        <span>Chromosomes: {CHROMOSOMES_LABEL[conclusion.chromosomes]}</span>
        {conclusion.note ? <span>“{conclusion.note}”</span> : null}
        <span className="embryo-results-model">{concludedBy(conclusion)}</span>
      </>
    ) : conclusion ? (
      <InfoTip
        className="segregation-warning"
        staticChild
        label={`CoGA’s results of this embryo changed since it was concluded: ${describeConclusion(conclusion)}`}
      >
        ⚠ made of an earlier result
      </InfoTip>
    ) : (
      <span className="segregation-not-called">none</span>
    )}
    {onConclude ? (
      <button
        type="button"
        className="variant-review-link no-print"
        aria-label={`${conclusion?.current ? 'Change the conclusion of' : 'Conclude'} ${sample}`}
        onClick={onConclude}
      >
        {conclusion?.current ? 'Change' : 'Conclude'}
      </button>
    ) : null}
  </div>
);

export default EmbryoConclusion;
