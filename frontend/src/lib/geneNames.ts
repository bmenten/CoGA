import { useQuery } from '@tanstack/react-query';

import api from './api';
import type { GeneSearchResultOut } from './apiSchema.generated';

/** The genes with a present, former or other name that starts with `query`. */
export const useGeneSuggestions = (query: string, enabled = true): GeneSearchResultOut[] => {
  const name = query.trim();
  const { data = [] } = useQuery<GeneSearchResultOut[]>({
    queryKey: ['gene-search', name],
    enabled: enabled && name.length >= 2,
    queryFn: async ({ signal }) =>
      (await api.get('/genes/search', { params: { q: name }, signal })).data as GeneSearchResultOut[],
  });
  return data;
};

const NAME_KINDS = { former: 'former name', alias: 'other name' } as const;

/** A suggested gene by its present symbol, with the name it was found by: "KMT2D, former name MLL2". */
export const suggestedGeneLabel = ({ symbol, matched_name: name, matched_kind: kind }: GeneSearchResultOut): string =>
  name && kind ? `${symbol}, ${NAME_KINDS[kind]} ${name}` : symbol;

/** The suggested genes whose present, former or other name is exactly `name`. */
export const genesNamed = (name: string, suggestions: GeneSearchResultOut[]): GeneSearchResultOut[] => {
  const typed = name.trim().toUpperCase();
  return suggestions.filter(({ symbol, matched_name: matched }) => (matched ?? symbol).toUpperCase() === typed);
};
