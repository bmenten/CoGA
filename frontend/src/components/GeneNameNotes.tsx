import type { GeneNameNoteOut } from '../lib/apiSchema.generated';

// A pasted gene list can hold more former names than a reader wants above the results.
const LINES_SHOWN = 6;

/**
 * What a search, a check or a page read the typed gene names as, in the server's own sentences
 * (`services/gene_names.py`): the names it could not read as a gene first, as a warning, then the
 * genes it read a former or other name as. Always above the results, an empty list included.
 */
const GeneNameNotes = ({ notes }: { notes: GeneNameNoteOut[] | undefined }) => {
  if (!notes?.length) return null;
  const warnings = notes.filter((note) => note.warning);
  const lines = [...warnings, ...notes.filter((note) => !note.warning)];
  const line = ({ text }: GeneNameNoteOut) => <p key={text}>{text}</p>;
  return (
    <div
      className={`status-note${warnings.length ? ' status-note--warning' : ''}`}
      role="note"
      aria-label="Gene names read"
    >
      {lines.slice(0, LINES_SHOWN).map(line)}
      {lines.length > LINES_SHOWN ? (
        <details>
          <summary>{lines.length - LINES_SHOWN} more gene names</summary>
          {lines.slice(LINES_SHOWN).map(line)}
        </details>
      ) : null}
    </div>
  );
};

export default GeneNameNotes;
