import { useState } from 'react';

import PubmedLinks from '../../components/PubmedLinks';
import { ACMG_CRITERIA, type AcmgCriterionCode, type AcmgSelection } from '../../lib/acmg';
import { readPmids } from '../../lib/pubmed';

// The longest note a criterion takes (AcmgCriterionSelection).
const MAX_NOTE_LENGTH = 1000;

/**
 * The publications a criterion rests on, typed or pasted as PubMed numbers or addresses. The
 * field keeps the text as typed; each number it can read is recorded, and what it cannot read is
 * named, as it is not saved.
 */
export function PmidsInput({
  code,
  pmids,
  onChange,
}: {
  code: string;
  pmids: string[];
  onChange: (pmids: string[]) => void;
}) {
  const [text, setText] = useState(() => pmids.join(', '));
  const { unread } = readPmids(text);
  return (
    <span className="criterion-pmids">
      <input
        type="text"
        className="cnv-evidence-field"
        aria-label={`Publications for ${code}`}
        aria-invalid={unread.length > 0}
        placeholder="PMIDs"
        value={text}
        onChange={(event) => {
          setText(event.target.value);
          onChange(readPmids(event.target.value).pmids);
        }}
      />
      {unread.length ? (
        <span className="cnv-section-hint" role="alert">
          Not a PubMed number, not saved: {unread.join(', ')}
        </span>
      ) : null}
    </span>
  );
}

/** For each criterion the analyst applied, a note and the publications it rests on. */
export function AcmgCriterionSourceFields({
  selections,
  onChange,
}: {
  selections: Partial<Record<AcmgCriterionCode, AcmgSelection>>;
  onChange: (code: AcmgCriterionCode, sources: Pick<AcmgSelection, 'note' | 'pmids'>) => void;
}) {
  const applied = ACMG_CRITERIA.flatMap(({ code }) => {
    const selection = selections[code];
    return selection?.accepted ? [selection] : [];
  });
  if (!applied.length) return null;
  return (
    <div className="acmg-modal-tags">
      <p className="acmg-modal-tags-label">What the checked criteria rest on</p>
      <p className="acmg-modal-tags-hint">
        Optional: a note and the publications, kept with the classification and in the signed record.
      </p>
      <ul className="criterion-sources">
        {applied.map(({ code, note, pmids }) => (
          <li key={code}>
            <span className="cnv-criterion-code">{code}</span>
            <input
              type="text"
              className="cnv-evidence-field"
              aria-label={`Note for ${code}`}
              placeholder="Note"
              maxLength={MAX_NOTE_LENGTH}
              value={note ?? ''}
              onChange={(event) => onChange(code, { note: event.target.value })}
            />
            <PmidsInput code={code} pmids={pmids ?? []} onChange={(next) => onChange(code, { pmids: next })} />
          </li>
        ))}
      </ul>
    </div>
  );
}

/** A criterion's note and publications after its text; nothing where the analyst gave neither. */
export const CriterionSources = ({ note, pmids }: { note?: string | null; pmids?: string[] }) => (
  <>
    {note ? ` ${note}` : ''}
    {pmids?.length ? (
      <>
        {' '}
        <PubmedLinks pmids={pmids} />
      </>
    ) : null}
  </>
);
