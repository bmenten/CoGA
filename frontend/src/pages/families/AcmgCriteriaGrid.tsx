import { useState } from 'react';

import {
  BENIGN_CRITERIA,
  PATHOGENIC_CRITERIA,
  STRENGTH_LABELS,
  capsOf,
  criteriaBlocking,
  exclusivePartners,
  type AcmgCriterionCode,
  type AcmgCriterionDef,
  type AcmgSelection,
  type AcmgStrength,
  type EarlierCriteria,
} from '../../lib/acmg';
import { formatDate } from '../../lib/format';

// Tooltip state for the custom hover popover.
type TipState = {
  def: AcmgCriterionDef;
  selection?: AcmgSelection;
  left: number;
  top: number;
  below: boolean;
};

// Tier label per ACMG code family (PVS/PS/PM/PP, BA/BS/BP).
const TIER_LABELS: Record<string, string> = {
  PVS: 'Very strong',
  PS: 'Strong',
  PM: 'Moderate',
  PP: 'Supporting',
  BA: 'Stand-alone',
  BS: 'Strong',
  BP: 'Supporting',
};

const codeFamily = (code: string): string => code.replace(/[0-9].*$/, '');

type FamilyGroupDef = {
  family: string;
  direction: 'pathogenic' | 'benign';
  items: AcmgCriterionDef[];
};

function groupFamilies(criteria: AcmgCriterionDef[]): FamilyGroupDef[] {
  const groups: FamilyGroupDef[] = [];
  for (const def of criteria) {
    const family = codeFamily(def.code);
    const last = groups[groups.length - 1];
    if (last && last.family === family) {
      last.items.push(def);
    } else {
      groups.push({ family, direction: def.direction, items: [def] });
    }
  }
  return groups;
}

// One column per ACMG code family, ordered left→right to mirror the green→red
// scale: benign (BA, BS, BP) on the left, then pathogenic from weakest to
// strongest (PP, PM, PS, PVS) so very-strong pathogenic sits on the far right.
function buildFamilyGroups(): FamilyGroupDef[] {
  const benign = groupFamilies(BENIGN_CRITERIA); // BA, BS, BP
  const pathogenic = groupFamilies(PATHOGENIC_CRITERIA).reverse(); // PP, PM, PS, PVS
  return [...benign, ...pathogenic];
}

const FAMILY_GROUPS = buildFamilyGroups();

type FamilyGroupProps = {
  group: FamilyGroupDef;
  selections: Record<string, AcmgSelection>;
  usedBefore: EarlierCriteria;
  onToggle: (code: AcmgCriterionCode, patch: Partial<AcmgSelection>) => void;
  onShowTip: (def: AcmgCriterionDef, selection: AcmgSelection | undefined, el: HTMLElement) => void;
  onHideTip: () => void;
};

function FamilyGroup({ group, selections, usedBefore, onToggle, onShowTip, onHideTip }: FamilyGroupProps) {
  return (
    <div className={`acmg-family acmg-family--${group.direction}`}>
      <div className="acmg-tier-label">
        {group.family} · {TIER_LABELS[group.family] ?? ''}
      </div>
      <div className="acmg-criteria-list">
        {group.items.map((def) => (
          <CriterionRow
            key={def.code}
            def={def}
            selection={selections[def.code]}
            excludedBy={criteriaBlocking(def.code, selections)}
            usedBefore={Boolean(usedBefore[def.code])}
            onToggle={onToggle}
            onShowTip={onShowTip}
            onHideTip={onHideTip}
          />
        ))}
      </div>
    </div>
  );
}

type CriterionRowProps = {
  def: AcmgCriterionDef;
  selection?: AcmgSelection;
  // The checked criteria never applied together with this one, or that leave it no strength
  // within a cap.
  excludedBy: AcmgCriterionCode[];
  usedBefore: boolean;
  onToggle: (code: AcmgCriterionCode, patch: Partial<AcmgSelection>) => void;
  onShowTip: (def: AcmgCriterionDef, selection: AcmgSelection | undefined, el: HTMLElement) => void;
  onHideTip: () => void;
};

function CriterionRow({ def, selection, excludedBy, usedBefore, onToggle, onShowTip, onHideTip }: CriterionRowProps) {
  const accepted = selection?.accepted ?? false;
  const strength = selection?.strength ?? def.defaultStrength;
  const suggested = (selection?.autoSuggested ?? false) && !accepted;
  const contraindicated = selection?.contraindicated ?? false;
  // Ruled out by the variant class — greyed as a hint, but still overridable.
  const notApplicable = (selection?.notApplicable ?? false) && !accepted;
  // Unchecked while a criterion it is never combined with is checked: checking it swaps them.
  // A criterion the data rules out or argues against keeps that mark.
  const excluded = !accepted && !notApplicable && !contraindicated && excludedBy.length > 0;

  return (
    <div
      className={[
        'acmg-criterion',
        def.direction === 'benign' ? 'acmg-criterion--benign' : '',
        accepted ? 'acmg-criterion--accepted' : '',
        suggested ? 'acmg-criterion--suggested' : '',
        contraindicated && !accepted ? 'acmg-criterion--against' : '',
        notApplicable ? 'acmg-criterion--na' : '',
        excluded ? 'acmg-criterion--excluded' : '',
      ]
        .filter(Boolean)
        .join(' ')}
      onMouseEnter={(event) => onShowTip(def, selection, event.currentTarget)}
      onMouseLeave={onHideTip}
    >
      <label className="analysis-checkbox">
        <input
          type="checkbox"
          checked={accepted}
          aria-label={`${def.code}: ${def.name}`}
          onChange={(event) => onToggle(def.code, { accepted: event.target.checked })}
          onFocus={(event) => onShowTip(def, selection, event.currentTarget.closest('.acmg-criterion') as HTMLElement)}
          onBlur={onHideTip}
        />
      </label>
      <span className="acmg-criterion-code">{def.code}</span>
      {accepted ? null : excluded ? (
        <span
          className="acmg-criterion-flag acmg-criterion-flag--excluded"
          aria-label={`Not combined with ${excludedBy.join(', ')}`}
        >
          ⊘
        </span>
      ) : usedBefore && !contraindicated && !notApplicable ? (
        <span className="acmg-criterion-flag acmg-criterion-flag--before" aria-label="Used before for this variant">
          ↺
        </span>
      ) : suggested && !contraindicated && !notApplicable ? (
        <span className="acmg-criterion-flag acmg-criterion-flag--consider" aria-label="Consider">
          ●
        </span>
      ) : contraindicated ? (
        <span className="acmg-criterion-flag acmg-criterion-flag--against" aria-label="Data argues against">
          ✕
        </span>
      ) : notApplicable ? (
        <span className="acmg-criterion-flag acmg-criterion-flag--na" aria-label="Not applicable">
          n/a
        </span>
      ) : null}
      <select
        className="acmg-criterion-strength"
        value={strength}
        aria-label={`${def.code} strength`}
        disabled={def.allowedStrengths.length <= 1}
        onChange={(event) => onToggle(def.code, { strength: event.target.value as AcmgStrength })}
      >
        {def.allowedStrengths.map((option) => (
          <option key={option} value={option}>
            {STRENGTH_LABELS[option]}
          </option>
        ))}
      </select>
    </div>
  );
}

type AcmgCriteriaGridProps = {
  // The dialog's selections by criterion code; a criterion that is not in it is unchecked.
  selections: Record<string, AcmgSelection>;
  // The criteria CoGA's other reviews of the variant applied, to confirm for this one.
  usedBefore: EarlierCriteria;
  onToggle: (code: AcmgCriterionCode, patch: Partial<AcmgSelection>) => void;
};

/** The ACMG criteria as checkboxes with their strength, one column per code family; hovering or
 * focusing one shows its evidence. */
export default function AcmgCriteriaGrid({ selections, usedBefore, onToggle }: AcmgCriteriaGridProps) {
  // Custom hover tooltip (native title only yields a help cursor here).
  const [tip, setTip] = useState<TipState | null>(null);
  const showTip = (def: AcmgCriterionDef, selection: AcmgSelection | undefined, el: HTMLElement) => {
    const rect = el.getBoundingClientRect();
    const below = rect.top < window.innerHeight / 2;
    setTip({
      def,
      selection,
      left: Math.min(rect.left, window.innerWidth - 340),
      top: below ? rect.bottom + 6 : rect.top - 6,
      below,
    });
  };
  const hideTip = () => setTip(null);
  const tipUse = tip ? usedBefore[tip.def.code] : undefined;

  return (
    <>
      <div className="acmg-family-grid">
        {FAMILY_GROUPS.map((group) => (
          <FamilyGroup
            key={group.family}
            group={group}
            selections={selections}
            usedBefore={usedBefore}
            onToggle={onToggle}
            onShowTip={showTip}
            onHideTip={hideTip}
          />
        ))}
      </div>
      {tip ? (
        <div
          className="acmg-tooltip"
          role="tooltip"
          style={
            tip.below
              ? { left: tip.left, top: tip.top }
              : { left: tip.left, bottom: window.innerHeight - tip.top }
          }
        >
          <p className="acmg-tooltip-title">
            {tip.def.code} · {tip.def.name}
          </p>
          <p className="acmg-tooltip-body">{tip.selection?.evidence ?? tip.def.description}</p>
          {tipUse ? (
            <p className="acmg-tooltip-before">
              Used before for this variant at {STRENGTH_LABELS[tipUse.strength]}: {tipUse.review.family_id},{' '}
              {tipUse.review.classification}, {formatDate(tipUse.review.classified_at)}. Confirm it before you
              check it here.
            </p>
          ) : null}
          {tip.selection?.contraindicated ? (
            <p className="acmg-tooltip-against">Data argues against applying this criterion.</p>
          ) : null}
          {exclusivePartners(tip.def.code).map((partner) => (
            <p key={partner.code} className="acmg-tooltip-exclusive">
              Not combined with {partner.code}: {partner.reason}.
            </p>
          ))}
          {capsOf(tip.def.code).map((cap) => (
            <p key={cap.codes.join('+')} className="acmg-tooltip-exclusive">
              Capped with {cap.codes.filter((code) => code !== tip.def.code).join(', ')}: {cap.reason}.
            </p>
          ))}
        </div>
      ) : null}
    </>
  );
}
