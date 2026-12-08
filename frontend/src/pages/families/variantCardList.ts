import { useCallback, useMemo, useState } from 'react';
import { useFamilyReadOnly } from '../../lib/familyAccess';
import { useCollapsedCards } from './CardCollapseToggle';
import { useUnfoldedExcludedCards } from './ExcludedCardBar';
import { geneDiseaseKey, useGeneDiseaseLinks } from './geneDiseaseLinks';
import type { SmallVariantTagDefinition } from './smallVariantTypes';
import { getTagDefinitionMap } from './smallVariantTags';

/**
 * What the variant cards of one list share, small and structural alike: which cards are folded
 * or show their detail, the excluded cards shown, and the gene–disease links of every gene on the
 * list (one lookup for the page). A card is known by its key, so a variant in two groups, or an SV
 * two callers called, folds on each card on its own.
 */
export const useVariantCardList = (
  genes: Array<string | null | undefined>,
  tags: SmallVariantTagDefinition[],
) => {
  // A reader in the family's projects sees the review but cannot change it.
  const readOnly = useFamilyReadOnly();
  const tagMap = useMemo(() => getTagDefinitionMap(tags), [tags]);
  // Which cards have the "More annotations" disclosure open, so the detail is built only for
  // those (collapsed is the default).
  const [openCardIds, setOpenCardIds] = useState<Set<string>>(() => new Set());
  const excludedCards = useUnfoldedExcludedCards();
  // The cards the analyst folded when done with them; an excluded card folds by its exclusion.
  const collapsedCards = useCollapsedCards();
  const geneDiseases = useGeneDiseaseLinks(genes);
  const setCardDetailsOpen = useCallback((cardKey: string, open: boolean) => {
    setOpenCardIds((prev) => {
      if (open === prev.has(cardKey)) return prev;
      const next = new Set(prev);
      if (open) next.add(cardKey);
      else next.delete(cardKey);
      return next;
    });
  }, []);
  // An excluded card is folded until it is shown; any other card until the analyst folded it.
  // One caret folds and opens both.
  const foldOf = useCallback(
    (cardKey: string, excluded: boolean) => ({
      folded: excluded ? !excludedCards.isUnfolded(cardKey) : collapsedCards.isCollapsed(cardKey),
      toggle: () => (excluded ? excludedCards.toggle(cardKey) : collapsedCards.toggle(cardKey)),
    }),
    [excludedCards, collapsedCards],
  );
  // One object until something the cards read changes, so a memoised card is not rendered again
  // by a render of the page around it.
  return useMemo(
    () => ({ readOnly, tagMap, openCardIds, setCardDetailsOpen, foldOf, geneDiseases }),
    [readOnly, tagMap, openCardIds, setCardDetailsOpen, foldOf, geneDiseases],
  );
};

export type VariantCardList = ReturnType<typeof useVariantCardList>;

/** A gene's disease links as a card's lines read them, from the list's one lookup. */
export const geneDiseaseStateOf = (list: VariantCardList, symbol?: string | null) => ({
  symbol,
  links: list.geneDiseases.bySymbol.get(geneDiseaseKey(symbol)),
  failed: list.geneDiseases.failed,
  onRetry: () => void list.geneDiseases.retry(),
});
