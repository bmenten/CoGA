import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { Link } from 'react-router';

import QueryFailure from '../../components/QueryFailure';
import api from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import type { MarkedSearchOut } from '../../lib/apiSchema.generated';
import { getErrorMessage } from '../../lib/errorMessage';
import { familyQueryKey } from '../../lib/useFamilyRecord';
import MarkedSearchEntry from './MarkedSearchEntry';
import { markedSearchCount, markedSearchRoute } from './markedSearches';

type MarkedSearchKind = MarkedSearchOut['kind'];

// The longest name the server takes (backend `MarkedSearchCreate`).
const MAX_NAME_LENGTH = 80;

// Of one of the family's analyses (`variantAnalysisOf`), read in the page's project.
type AnalysisRead = { familyId: string; analysis: string | null; projectId?: string };

const useMarkedSearches = ({ familyId, analysis, projectId }: AnalysisRead, kind?: MarkedSearchKind) => {
  const params = { analysis: analysis ?? undefined, project_id: projectId, kind };
  return useQuery<MarkedSearchOut[]>({
    queryKey: familyQueryKey(familyId, 'marked-searches', params),
    // Read again each time a page opens: an import since moves what it says of the family's data.
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () => (await api.get(apiPath`/families/${familyId}/marked-searches`, { params })).data,
  });
};

/** What a mark or a removal changes: the lists, what was searched of the requested panels, the audit
 * trail, and whether a signed version matches. */
const refreshAfterChange = (queryClient: QueryClient, familyId: string) =>
  Promise.all(
    ['marked-searches', 'requested-panels', 'clinical-audit', 'report-signout-check'].map((query) =>
      queryClient.invalidateQueries({ queryKey: familyQueryKey(familyId, query) }),
    ),
  );

/** The marked searches with what opens one again and, for whoever may review the family, removes it. */
const MarkedSearchList: React.FC<AnalysisRead & { searches: MarkedSearchOut[]; readOnly: boolean }> = ({
  familyId,
  analysis,
  projectId,
  searches,
  readOnly,
}) => {
  const queryClient = useQueryClient();
  const removal = useMutation({
    mutationFn: (id: string) =>
      api.delete(apiPath`/families/${familyId}/marked-searches/${id}`, { params: { project_id: projectId } }),
    onSettled: () => refreshAfterChange(queryClient, familyId),
  });
  return (
    <>
      <ul className="report-signed-list">
        {searches.map((search) => (
          <MarkedSearchEntry
            key={search.id}
            search={search}
            actions={
              <span className="no-print">
                {' · '}
                <Link to={markedSearchRoute(familyId, search, analysis)}>Open</Link>
                {readOnly ? null : (
                  <>
                    {' · '}
                    <button
                      type="button"
                      className="button-link"
                      aria-label={`Remove the marked search ${search.name}`}
                      disabled={removal.isPending}
                      onClick={() => removal.mutate(search.id)}
                    >
                      Remove
                    </button>
                  </>
                )}
              </span>
            }
          />
        ))}
      </ul>
      {removal.isError ? (
        <p className="report-paragraph" role="alert">
          {getErrorMessage(removal.error, 'The marked search could not be removed')}
        </p>
      ) : null}
    </>
  );
};

/** The live report's section: the searches marked for the analysis it signs out (REQ-TRACE-032). */
export const ReportMarkedSearches: React.FC<AnalysisRead & { readOnly: boolean }> = (props) => {
  const { data: searches, isError, error, refetch } = useMarkedSearches(props);
  return (
    <section className="surface-card report-signed-checks" aria-label="Marked searches">
      <h2 className="report-audit-heading">Marked searches</h2>
      {isError ? (
        <QueryFailure what="the marked searches" error={error} onRetry={() => void refetch()} />
      ) : searches?.length ? (
        <MarkedSearchList {...props} searches={searches} />
      ) : (
        <p className="report-paragraph">{searches ? 'No search is marked for this analysis.' : 'Loading…'}</p>
      )}
    </section>
  );
};

type MarkSearchProps = AnalysisRead & {
  kind: MarkedSearchKind;
  query: string;
  suggestName: () => string;
  searchFailed: boolean;
};

const LIST_PATHS: Record<MarkedSearchKind, ReturnType<typeof raw>> = {
  small_variants: raw('small-variants'),
  structural_variants: raw('structural-variants'),
};

/** The button that marks one search, and the name it asks for. */
const MarkSearchForm: React.FC<MarkSearchProps> = ({ familyId, kind, query, suggestName, searchFailed }) => {
  const queryClient = useQueryClient();
  // The name being given; null while the search is not being marked.
  const [name, setName] = useState<string | null>(null);
  const { mutate, reset, data: marked, error, isPending } = useMutation({
    mutationFn: async (given: string): Promise<MarkedSearchOut> =>
      (await api.post(apiPath`/families/${familyId}/${LIST_PATHS[kind]}/marked-searches?${raw(query)}`, { name: given }))
        .data,
    onSuccess: async () => {
      setName(null);
      await refreshAfterChange(queryClient, familyId);
    },
  });
  if (name === null) {
    return (
      <p className="report-paragraph">
        <button
          type="button"
          className="button-secondary"
          disabled={searchFailed}
          onClick={() => {
            reset();
            setName(suggestName().slice(0, MAX_NAME_LENGTH));
          }}
        >
          Mark this search for the analysis
        </button>
        {marked ? <span role="status"> Marked “{marked.name}”: {markedSearchCount(marked)}.</span> : null}
      </p>
    );
  }
  return (
    <form
      className="variant-save-panel-row"
      onSubmit={(event) => {
        event.preventDefault();
        mutate(name);
      }}
    >
      <input
        aria-label="Name of the marked search"
        maxLength={MAX_NAME_LENGTH}
        placeholder="Name of this search"
        value={name}
        onChange={(event) => setName(event.target.value)}
      />
      <span>
        <button type="submit" className="form-button" disabled={!name.trim() || searchFailed || isPending}>
          {isPending ? 'Marking…' : 'Mark'}
        </button>{' '}
        <button type="button" className="button-link" onClick={() => setName(null)}>
          Cancel
        </button>
      </span>
      {error ? <span role="alert">{getErrorMessage(error, 'The search could not be marked')}</span> : null}
    </form>
  );
};

/**
 * Marks the search a variant page shows for the analysis (REQ-TRACE-032), under a name the analyst
 * gives, and lists the page's marked searches. The server reads `query`, the list's own request, and
 * counts the variants itself. `searchFailed`: the page shows no result for its search, and one the
 * page itself refuses (a location it cannot read) would be marked without that filter.
 */
export const MarkSearch: React.FC<MarkSearchProps & { readOnly: boolean }> = ({ readOnly, ...props }) => {
  const { data: searches, isError, error, refetch } = useMarkedSearches(props, props.kind);
  return (
    <section className="variant-save-panel" aria-label="Marked searches">
      {/* Another search starts anew: what was said of the one before is not of this one. */}
      {readOnly ? null : <MarkSearchForm key={props.query} {...props} />}
      {isError ? (
        <QueryFailure what="the marked searches" error={error} onRetry={() => void refetch()} />
      ) : searches?.length ? (
        <details className="variant-saved-disclosure">
          <summary>Marked searches ({searches.length})</summary>
          <MarkedSearchList {...props} searches={searches} readOnly={readOnly} />
        </details>
      ) : (
        <p className="report-drift-meta">{searches ? 'No search of this page is marked for this analysis.' : 'Loading…'}</p>
      )}
    </section>
  );
};
