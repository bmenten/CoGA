// ClinGen copy-number variant (CNV) classification types. The criteria themselves are the
// server's (backend/app/services/cnv_acmg_points.py), read from criteria.generated.ts.

export type CnvKind = 'loss' | 'gain';

export interface CnvCriterionDef {
  code: string;
  name: string;
  /** ClinGen evidence section: '1' | '2' | '3' | '4' | '5'. */
  section: string;
  defaultPoints: number;
  minPoints: number;
  maxPoints: number;
}

/**
 * A rule the accepted rows of one group keep together: one row of them applies, or their points
 * stay within the maximum they share. The server refuses a save that breaks one
 * (cnv_acmg_points.ONE_OF_GROUPS, GROUP_MAXIMA).
 */
export interface CnvGroupRule {
  codes: string[];
  /** How the rule reads in its section: "4A–4C count at most +0.90 together". */
  text: string;
  /** What the evaluator does about accepted rows that break it: "leave one ticked". */
  remedy: string;
  /** Whether so many accepted rows of the group, counting for `points` together, keep it. */
  allows: (rows: number, points: number) => boolean;
}

export interface CnvSuggestion {
  code: string;
  points: number;
  /**
   * What CoGA read from the SV and, where it needs saying, the rule it read it by: the
   * criterion's note, saved and signed with it. Never an instruction to the evaluator.
   */
  evidence: string;
  /**
   * What the criterion asks beyond that, for the evaluator to add; null when what CoGA read is
   * all it asks. A suggestion with nothing left to add opens ticked. One with something left
   * opens marked and unticked, and the dialog shows this under its row without saving it: an
   * evaluator who ticks the row signs what was read, not CoGA's caveat.
   */
  asks: string | null;
}

/** Analyst working state for a single criterion in the modal. */
export interface CnvSelection {
  code: string;
  points: number;
  accepted: boolean;
  evidence?: string;
  /** The PubMed numbers the analyst rests it on. */
  pmids: string[];
  autoSuggested: boolean;
}

export interface CnvClassification {
  pointTotal: number;
  classKey: string;
  classLabel: string;
}
