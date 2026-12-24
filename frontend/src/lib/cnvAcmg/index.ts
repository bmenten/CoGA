// Public API for the ClinGen 2019 CNV classification engine.

import { cnvCriteriaForKind } from './criteria';
import type { CnvKind, CnvSelection, CnvSuggestion } from './types';

export * from './types';
export {
  CNV_CLASS_LABELS,
  CNV_LOSS_CRITERIA,
  CNV_GAIN_CRITERIA,
  CNV_GROUP_RULES,
  CNV_SECTION_TITLES,
  cnvCriteriaForKind,
  cnvCriterionMap,
} from './criteria';
export { computeCnvClassification, classKeyForPoints, cnvGroupRulesBroken, cnvPointsInRange } from './score';
export { formatCnvPoints } from './format';
export {
  evaluateCnv,
  cnvKindForType,
  cnvGeneCountMode,
  cnvGeneCountHint,
  cnvGeneCountTier,
  type CnvOverlappedGene,
  type CnvVariantInput,
  type CnvGeneCountMode,
} from './evaluate';
export {
  cnvBenignFact,
  cnvGeneFact,
  cnvGenesWithoutRow,
  cnvRegionEstablished,
  cnvRegionFact,
  suggestDosage,
} from './dosage';

/** What a saved CNV classification holds of a criterion, of which the dialog reads the evaluator's
 * own decision; whether CoGA suggested it is read afresh. */
interface SavedCnvCriterion {
  code: string;
  points: number;
  accepted: boolean;
  evidence?: string | null;
  pmids: string[];
}

/**
 * Whether a suggestion opens ticked: only one that carries no points and asks nothing more of the
 * evaluator (1A over an exon, 3A). CoGA ticks no row that carries points, so every new
 * classification opens at 0.00 and no class is saved that nobody chose. The dialog names every
 * other suggestion on top.
 */
export const cnvSuggestionOpensTicked = ({ points, asks }: CnvSuggestion): boolean =>
  points === 0 && asks === null;

/**
 * Build the modal's working selection list for every criterion of the given kind.
 * What the evaluator decided is the saved classification's — its points, its tick and its note; what
 * CoGA suggests is read afresh, as the evidence the save freezes is. Criteria with neither are
 * present but unaccepted at their default points. A suggestion is marked and has its note, ticked or
 * not (`cnvSuggestionOpensTicked`). The suggestions are those for this kind
 * (`evaluateCnv(input, kind)`): another kind's would bring its sections 2 and 3 and their notes.
 */
export const buildInitialCnvSelections = (
  kind: CnvKind,
  suggestions: CnvSuggestion[],
  saved?: SavedCnvCriterion[],
): CnvSelection[] => {
  const suggestionMap = new Map(suggestions.map((s) => [s.code, s]));
  const savedMap = new Map((saved ?? []).map((s) => [s.code, s]));
  return cnvCriteriaForKind(kind).map((def) => {
    const savedSelection = savedMap.get(def.code);
    const suggestion = suggestionMap.get(def.code);
    if (savedSelection) {
      return {
        code: def.code,
        points: savedSelection.points,
        accepted: savedSelection.accepted,
        evidence: savedSelection.evidence ?? suggestion?.evidence,
        pmids: savedSelection.pmids,
        // Marked by what CoGA suggests now, never by what it suggested when the classification was
        // saved: a saved classification is re-saved with the evidence of today, and the signed
        // record names from this mark what CoGA suggested and the evaluator did not apply.
        autoSuggested: suggestion !== undefined,
      };
    }
    if (suggestion) {
      return {
        code: def.code,
        points: suggestion.points,
        accepted: cnvSuggestionOpensTicked(suggestion),
        evidence: suggestion.evidence,
        pmids: [],
        autoSuggested: true,
      };
    }
    return {
      code: def.code,
      points: def.defaultPoints,
      accepted: false,
      evidence: undefined,
      pmids: [],
      autoSuggested: false,
    };
  });
};
