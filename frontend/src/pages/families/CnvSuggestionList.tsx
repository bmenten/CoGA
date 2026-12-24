import { cnvSuggestionOpensTicked, formatCnvPoints, type CnvSuggestion } from '../../lib/cnvAcmg';

/**
 * What CoGA suggests for the SV without scoring it, named on top of the CNV classification dialog
 * so that no suggestion is overlooked, with what CoGA read, in the order of the sections. A
 * criterion the evaluator ticked says so. Left out is only a suggestion CoGA ticks itself (1A, 3A),
 * while it is ticked: one that a saved classification does not hold is named. Above the list, what
 * CoGA could not read and so does not suggest: silence would read as nothing to suggest.
 */
export default function CnvSuggestionList({
  suggestions,
  ticked,
  genesRead,
}: {
  suggestions: CnvSuggestion[];
  /** The codes of the criteria that are ticked now. */
  ticked: ReadonlySet<string>;
  /** Whether CoGA could count the protein-coding genes the SV hits. */
  genesRead: boolean;
}) {
  const named = suggestions.filter(
    (suggestion) => !(cnvSuggestionOpensTicked(suggestion) && ticked.has(suggestion.code)),
  );
  return (
    <>
      {genesRead ? null : (
        <p className="variant-workspace-feedback variant-workspace-feedback--warning">
          CoGA could not read which protein-coding genes this SV hits: it holds no transcripts for this
          assembly or chromosome, or the call does not say where the other end of the breakend lies. It
          suggests no gene content (section 1) and no gene count (section 3): count the genes yourself.
        </p>
      )}
      {named.length ? (
        <section className="cnv-suggestions" aria-labelledby="cnv-suggestions-title">
          <p id="cnv-suggestions-title">Suggested by CoGA, not scored until you tick it:</p>
          <ul>
            {named.map(({ code, points, evidence }) => (
              <li key={code}>
                <strong>
                  {code}
                  {points ? ` (${formatCnvPoints(points)})` : ''}
                </strong>
                {`: ${evidence}`}
                {ticked.has(code) ? ' Ticked.' : ''}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </>
  );
}
