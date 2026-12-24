import React, { useId, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import ModalDialog from '../../components/ModalDialog';
import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type {
  PgtConclusionChoicesOut,
  PgtEmbryoConclusionIn,
  PgtEmbryoConclusionOut,
  PgtEmbryoConclusionUpdate,
  ServedPgtAnalysisOut,
} from '../../lib/apiSchema.generated';
import type { ApiFamilyRecord } from '../../lib/apiTypes';
import { embryoClassificationsAt } from '../../lib/embryoSegregation';
import { getErrorMessage } from '../../lib/errorMessage';
import { isReviewConflict, withReviewVersion } from '../../lib/reviewConcurrency';
import { familyQueryKey } from '../../lib/useFamilyRecord';
import EmbryoCall from './EmbryoCall';
import EmbryoCopyNumber from './EmbryoCopyNumber';
import {
  CHOICE_MEANING,
  CHROMOSOMES_LABEL,
  CONCLUSION_BESIDE_CALLS,
  RESULT_LABEL,
  describeConclusion,
  noAbnormalitySeenLimits,
  type ConcludedChromosomes,
  type ConcludedResult,
} from './pgtConclusionWording';

type Choice<Code> = { code: Code; needsNote: boolean };

/** One choice of a list, none until the analyst takes one. */
const ChoiceSelect = <Code extends ConcludedResult | ConcludedChromosomes>({
  label,
  words,
  choices,
  value,
  isFirst,
  onChange,
}: {
  label: string;
  words: Record<Code, string>;
  choices: Choice<Code>[];
  value: Code | undefined;
  isFirst: boolean;
  onChange: (code: Code | undefined) => void;
}) => (
  <select
    aria-label={label}
    // The dialog opens on its first choice: the chip of a call beside it would show its tip over the form.
    // eslint-disable-next-line jsx-a11y/no-autofocus
    autoFocus={isFirst}
    value={value ?? ''}
    onChange={(event) => onChange(choices.find(({ code }) => code === event.target.value)?.code)}
  >
    <option value="">Choose…</option>
    {choices.map(({ code }) => (
      <option key={code} value={code}>
        {words[code]}
        {CHOICE_MEANING[code] ? ` (${CHOICE_MEANING[code]})` : ''}
      </option>
    ))}
  </select>
);

/** The form for the embryo as `analysis` reads it: the page gives it anew when that or the conclusion changes. */
const ConclusionForm: React.FC<{
  family: ApiFamilyRecord;
  analysis: ServedPgtAnalysisOut;
  choices: PgtConclusionChoicesOut;
  /** The conclusion that stands: one made of an earlier result is concluded anew. */
  standing: PgtEmbryoConclusionOut | null;
  isPending: boolean;
  onSave: (conclusion: PgtEmbryoConclusionIn) => void;
  children: React.ReactNode;
}> = ({ family, analysis, choices, standing, isPending, onSave, children }) => {
  const noteId = useId();
  const { sample } = choices;
  const [results, setResults] = useState<Record<number, ConcludedResult | undefined>>(() =>
    Object.fromEntries((standing?.results ?? []).map(({ position, result }) => [position, result])),
  );
  const [chromosomes, setChromosomes] = useState(standing?.chromosomes);
  const [note, setNote] = useState(standing?.note ?? '');

  const offered = choices.indications.map(({ position, results: allowed }) => ({
    position,
    allowed: allowed.map(({ result, needs_note }) => ({ code: result, needsNote: needs_note })),
  }));
  const offeredChromosomes = choices.chromosomes.map(({ chromosomes: code, needs_note }) => ({
    code,
    needsNote: needs_note,
  }));
  const whyNeeded = [
    ...(offered.some(({ position, allowed }) =>
      allowed.some(({ code, needsNote }) => needsNote && code === results[position]),
    )
      ? ['why this result, where CoGA called another or none']
      : []),
    ...(offeredChromosomes.some(({ code, needsNote }) => needsNote && code === chromosomes)
      ? [
          chromosomes === 'no_abnormality_seen'
            ? 'why nothing was seen where CoGA lists a gain or loss, or did not read every chromosome'
            : 'what you saw of the chromosomes, such as “trisomy 21”',
        ]
      : []),
  ];
  const concluded = offered.flatMap(({ position }) => {
    const result = results[position];
    return result ? [{ position, result }] : [];
  });
  const complete = concluded.length === offered.length && (!whyNeeded.length || note.trim() !== '');

  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (chromosomes) onSave({ results: concluded, chromosomes, note: note.trim() || null });
      }}
    >
      <table className="analysis-table embryo-results-table">
        <thead>
          <tr>
            <th scope="col">{sample}</th>
            <th scope="col">CoGA</th>
            <th scope="col">Your conclusion</th>
          </tr>
        </thead>
        <tbody>
          {analysis.indications.map((indication, index) => (
            <tr key={indication.position}>
              <th scope="row">
                {indication.label} <span className="embryo-results-model">{indication.inheritance_model}</span>
              </th>
              <td>
                <div className="family-member-status-chips">
                  <EmbryoCall
                    embryoClass={embryoClassificationsAt(analysis, indication).get(sample)}
                    indication={indication}
                  />
                </div>
              </td>
              <td>
                <ChoiceSelect
                  label={`${sample}: genetic result at ${indication.label}`}
                  words={RESULT_LABEL}
                  choices={offered.find(({ position }) => position === indication.position)?.allowed ?? []}
                  value={results[indication.position]}
                  isFirst={index === 0}
                  onChange={(result) => setResults((held) => ({ ...held, [indication.position]: result }))}
                />
              </td>
            </tr>
          ))}
          <tr>
            <th scope="row">Chromosomes</th>
            <td>
              <EmbryoCopyNumber family={family} sample={sample} copyNumber={analysis.copy_number} />
            </td>
            <td>
              <ChoiceSelect
                label={`${sample}: chromosomes`}
                words={CHROMOSOMES_LABEL}
                choices={offeredChromosomes}
                value={chromosomes}
                isFirst={!analysis.indications.length}
                onChange={setChromosomes}
              />
            </td>
          </tr>
        </tbody>
      </table>
      <div className="space-y-1">
        <label className="field-label" htmlFor={noteId}>
          Note
        </label>
        <textarea
          id={noteId}
          className="variant-review-textarea"
          rows={3}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
        {whyNeeded.length ? <p className="table-subtle">Needed: {whyNeeded.join(', and ')}.</p> : null}
      </div>
      {chromosomes === 'no_abnormality_seen' ? (
        <p className="table-subtle">{noAbnormalitySeenLimits(analysis.copy_number, [sample])}</p>
      ) : null}
      <p className="table-subtle">{CONCLUSION_BESIDE_CALLS}</p>
      <div className="inline-actions modal-actions">
        {children}
        <button type="submit" className="form-button" disabled={!chromosomes || !complete || isPending}>
          {isPending ? 'Saving…' : 'Save conclusion'}
        </button>
      </div>
    </form>
  );
};

/**
 * An analyst's conclusion of one embryo: a genetic result at each indication and what they saw of its
 * chromosomes, beside what CoGA reads there. Which results may follow a call, and which need a note, the
 * server says (`conclusion_choices`). A save is refused (409) when a colleague concluded meanwhile, or when
 * CoGA reads the embryo otherwise by then: the page is read again and the form starts from it.
 */
const EmbryoConclusionDialog: React.FC<{
  family: ApiFamilyRecord;
  sample: string;
  analysis: ServedPgtAnalysisOut;
  onSaved: (analysis: ServedPgtAnalysisOut) => void;
  onConflict: () => void;
  onClose: () => void;
}> = ({ family, sample, analysis, onSaved, onConflict, onClose }) => {
  const headingId = useId();
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: async (update: PgtEmbryoConclusionUpdate) =>
      (await api.put<ServedPgtAnalysisOut>(apiPath`/families/${family.family_id}/pgt-analysis/conclusion`, update)).data,
    onSuccess: (saved) => {
      onSaved(saved);
      onClose();
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: familyQueryKey(family.family_id, 'clinical-audit') }),
        // Whether the live content is still what was signed.
        queryClient.invalidateQueries({ queryKey: familyQueryKey(family.family_id, 'report-signout-check') }),
      ]);
    },
    onError: (failure) => {
      if (isReviewConflict(failure)) onConflict();
    },
  });
  const choices = analysis.conclusion_choices.find((offered) => offered.sample === sample);
  const embryo = analysis.combined.find((combined) => combined.sample === sample);
  if (!choices || !embryo) return null;
  const { conclusion } = embryo;
  const send = (next: PgtEmbryoConclusionIn | null) =>
    save.mutate(withReviewVersion({ sample, conclusion: next, reading: choices.reading }, conclusion));

  return (
    <ModalDialog labelledBy={headingId} onClose={onClose} closeOnBackdrop={false} discardMessage="Discard your unsaved conclusion?">
      {(requestClose) => (
        <div className="space-y-3">
          <div>
            <p className="page-kicker">Conclusion</p>
            <h2 id={headingId} className="section-title">
              Embryo {sample}
            </h2>
          </div>
          {save.isError ? (
            <p className="status-note status-note--error" role="alert">
              {getErrorMessage(save.error, 'The conclusion could not be saved.')}
            </p>
          ) : null}
          {conclusion && !conclusion.current ? (
            <p className="status-note status-note--warning" role="note">
              ⚠ CoGA’s results of this embryo changed since it was concluded: {describeConclusion(conclusion)}
            </p>
          ) : null}
          <ConclusionForm
            key={`${choices.reading} ${conclusion?.updated_at}`}
            family={family}
            analysis={analysis}
            choices={choices}
            standing={conclusion?.current ? conclusion : null}
            isPending={save.isPending}
            onSave={send}
          >
            {conclusion ? (
              <button type="button" className="button-secondary" disabled={save.isPending} onClick={() => send(null)}>
                Remove the conclusion
              </button>
            ) : null}
            <button type="button" className="button-secondary" onClick={requestClose}>
              Cancel
            </button>
          </ConclusionForm>
        </div>
      )}
    </ModalDialog>
  );
};

export default EmbryoConclusionDialog;
