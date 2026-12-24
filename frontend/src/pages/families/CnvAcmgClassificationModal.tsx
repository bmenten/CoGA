import { useMemo, useState, type MouseEvent } from 'react';
import { useModalDialog } from '../../lib/useModalDialog';

import {
  buildInitialCnvSelections,
  cnvCriteriaForKind,
  cnvCriterionMap,
  cnvGeneCountHint,
  cnvGroupRulesBroken,
  cnvKindForType,
  CNV_GROUP_RULES,
  CNV_SECTION_TITLES,
  computeCnvClassification,
  evaluateCnv,
  formatCnvPoints,
  type CnvKind,
  type CnvSelection,
  type CnvVariantInput,
} from '../../lib/cnvAcmg';
import ClassDifferenceReason from './ClassDifferenceReason';
import ClassifiedForFields from './ClassifiedForFields';
import CnvPointsInput from './CnvPointsInput';
import CnvScaleBar from './CnvScaleBar';
import CnvSuggestionList from './CnvSuggestionList';
import { cnvDosageNotes } from './cnvDosageNotes';
import { PmidsInput } from './CriterionSources';
import EarlierClassifications from './EarlierClassifications';
import { ACMG_CLASSIFICATION_TAG_KEYS, normalizeReviewClassification } from './smallVariantTags';
import { svParentsText, svWithParents } from './structuralVariantParents';
import { svReportedAsGene } from './svGeneLocation';
import type {
  StructuralVariant,
  StructuralVariantReviewSavePayload,
} from './structuralVariantSearch';
import ReadOnlyNote from '../../components/ReadOnlyNote';
import { READ_ONLY_HINT, useFamilyReadOnly } from '../../lib/familyAccess';

type CnvAcmgClassificationModalProps = {
  variant: StructuralVariant;
  onClose: () => void;
  onSave: (payload: StructuralVariantReviewSavePayload) => Promise<void>;
  isPending?: boolean;
  errorMessage?: string | null;
};

// What the suggestions read from the SV row the dialog was opened on.
const suggestionInput = (variant: StructuralVariant): CnvVariantInput => ({
  type: variant.type,
  dosage: variant.cnv_dosage,
  inheritance: variant.annotation_extra?.inheritance ?? null,
  geneCount: variant.gene_count,
  genes: variant.gene_location?.genes ?? [],
});

export default function CnvAcmgClassificationModal({
  variant,
  onClose,
  onSave,
  isPending = false,
  errorMessage = null,
}: CnvAcmgClassificationModalProps) {
  // A reader in the family's projects sees the review but cannot change it.
  const readOnly = useFamilyReadOnly();
  const savedKind = variant.review?.cnv_acmg?.kind;
  // The dialog opens on the kind a saved classification was scored as; else on the copy change
  // the server reads from the SV (`copy_change`), which for a CNV is what its carriers' copy
  // numbers say; else, for an SV that changes no copy number, on the kind of its type.
  const [kind, setKind] = useState<CnvKind>(
    savedKind ?? variant.copy_change ?? cnvKindForType(variant.type),
  );

  // What CoGA suggests for the SV, per kind.
  const suggestions = useMemo(() => {
    const input = suggestionInput(variant);
    return { loss: evaluateCnv(input, 'loss'), gain: evaluateCnv(input, 'gain') };
  }, [variant]);

  // One set of selections per kind, each seeded from the suggestions for that kind
  // and from the saved criteria when the saved classification is of that kind. Switching kind
  // shows the other kind's set: what was changed by hand stays with the kind it was changed in,
  // and only the set shown is saved.
  const [selectionsByKind, setSelectionsByKind] = useState<Record<CnvKind, CnvSelection[]>>(() => {
    const saved = variant.review?.cnv_acmg?.criteria;
    const seed = (k: CnvKind) =>
      buildInitialCnvSelections(k, suggestions[k], savedKind === k ? saved : undefined);
    return { loss: seed('loss'), gain: seed('gain') };
  });

  const selections = selectionsByKind[kind];
  const classification = useMemo(
    () => computeCnvClassification(kind, selections),
    [kind, selections],
  );
  // The rules over several rows that the accepted criteria break (two rows of which one
  // applies, rows past the maximum they share): the server refuses such a save, so the dialog
  // says so beside Save and does not offer it.
  const brokenRules = useMemo(() => cnvGroupRulesBroken(kind, selections), [kind, selections]);
  const brokenRulesNote =
    brokenRules.length > 0
      ? brokenRules.map((rule) => `${rule.text}: ${rule.remedy} before you save.`).join(' ')
      : null;

  // Why the class differs from one another review in CoGA gives the SV.
  const [differenceReason, setDifferenceReason] = useState('');
  const [classifiedFor, setClassifiedFor] = useState(variant.review?.classified_for ?? null);
  const shownClass = normalizeReviewClassification(variant.review?.classification, variant.review?.tags);

  const updateSelection = (code: string, patch: Partial<CnvSelection>) => {
    setSelectionsByKind((current) => ({
      ...current,
      [kind]: current[kind].map((selection) =>
        selection.code === code ? { ...selection, ...patch } : selection,
      ),
    }));
  };

  const sections = useMemo(() => {
    const defs = cnvCriteriaForKind(kind);
    const grouped = new Map<string, typeof defs>();
    defs.forEach((def) => {
      const list = grouped.get(def.section) ?? [];
      list.push(def);
      grouped.set(def.section, list);
    });
    return Array.from(grouped.entries());
  }, [kind]);

  // What to keep in mind per section: what ClinGen's dosage curation holds without a row of section 2
  // and what of it could not be read, how section 3 counts genes for this SV, what the parents show
  // beside the inheritance of section 5, which ticks nothing, and the rules several rows of a
  // section keep together.
  const sectionHints = useMemo(() => {
    const criteria = cnvCriterionMap(kind);
    const parentsText = svParentsText(svWithParents(variant));
    const hints: Record<string, string[]> = {
      '2': cnvDosageNotes(variant.cnv_dosage, kind),
      '3': [cnvGeneCountHint(variant.type)],
      ...(parentsText ? { '5': [parentsText] } : {}),
    };
    CNV_GROUP_RULES.forEach((rule) => {
      (hints[criteria[rule.codes[0]].section] ??= []).push(`${rule.text}.`);
    });
    return hints;
  }, [kind, variant]);

  const selectionMap = useMemo(
    () => Object.fromEntries(selections.map((selection) => [selection.code, selection])),
    [selections],
  );

  const [tip, setTip] = useState<{ text: string; top: number; left: number } | null>(null);
  const showTip = (text: string) => (event: MouseEvent<HTMLElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    setTip({ text, top: rect.bottom + 6, left: rect.left });
  };
  const hideTip = () => setTip(null);

  const handleSave = async () => {
    // The class this dialog sets replaces every ACMG class tag the review holds, as the review
    // dialog's chosen class does: a class tag outranks a class label in the class a
    // review shows (`normalizeReviewClassification`), so one kept beside the CNV class would show
    // instead of it. The review's other tags go back as they are.
    const classTags: readonly string[] = ACMG_CLASSIFICATION_TAG_KEYS;
    const payload: StructuralVariantReviewSavePayload = {
      classification: classification.classLabel,
      tags: (variant.review?.tags ?? []).filter((tag) => !classTags.includes(tag)),
      note: variant.review?.note ?? undefined,
      cnv_acmg: {
        kind,
        criteria: selections.map((selection) => ({
          code: selection.code,
          points: selection.points,
          accepted: selection.accepted,
          evidence: selection.evidence ?? undefined,
          pmids: selection.pmids,
          auto_suggested: selection.autoSuggested,
        })),
        point_total: classification.pointTotal,
        classification: classification.classLabel,
      },
      // The caller whose row this dialog was opened on: the save freezes that row's
      // evidence, the one the criteria above were suggested from.
      source: variant.source ?? null,
      class_difference_reason: differenceReason.trim() || undefined,
      classified_for: classifiedFor,
    };
    await onSave(payload);
  };

  // Escape, focus trap, and a check before unsaved input is discarded.
  const dialog = useModalDialog({
    onClose,
    discardMessage: 'Discard your unsaved changes to this CNV classification?',
  });

  return (
    <div className="modal-backdrop" role="presentation" {...dialog.backdropProps}>
      <div
        className="modal-surface surface-card variant-review-modal acmg-modal cnv-acmg-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="cnv-acmg-classification-title"
        ref={dialog.dialogRef}
        tabIndex={-1}
        {...dialog.surfaceProps}
      >
        <div className="variant-review-modal-header">
          <div className="variant-review-modal-summary">
            <p className="page-kicker">ClinGen CNV classification</p>
            <h2 id="cnv-acmg-classification-title" className="section-title">
              {variant.type || 'SV'} · {variant.chr}:{variant.start.toLocaleString()}-
              {variant.end.toLocaleString()}
              {/* The gene the caller lists first, which the report names the SV by: marked as the
                  caller's where the card is headed by another of the genes the SV overlaps. */}
              {variant.gene ? ` · ${variant.gene}${svReportedAsGene(variant) ? ' (caller’s gene)' : ''}` : ''}
              {/* The caller whose row this is: another caller's call of the SV is evidence of its
                  own, and the save freezes this row's. */}
              {variant.source ? ` · ${variant.source} call` : ''}
            </h2>
            <p className="variant-review-modal-subtitle">
              Semi-automatic decision support (Riggs et al., 2020). Confirm every criterion before
              clinical use.
            </p>
          </div>
          <label className="variant-summary-select-field">
            <span>CNV type</span>
            <select value={kind} onChange={(event) => setKind(event.target.value as CnvKind)}>
              <option value="loss">Copy-number loss</option>
              <option value="gain">Copy-number gain</option>
            </select>
          </label>
        </div>

        <CnvScaleBar classification={classification} />

        <div className="variant-review-modal-body acmg-modal-body">
          {errorMessage ? (
            <div className="variant-workspace-feedback variant-workspace-feedback--error">
              {errorMessage}
            </div>
          ) : null}
          {variant.review?.acmg_unreadable ? (
            <div
              className="variant-workspace-feedback variant-workspace-feedback--warning"
              role="alert"
            >
              The CNV classification stored for this variant could not be read, so its criteria are not
              shown below. Saving replaces it with what you select here.
            </div>
          ) : null}

          <CnvSuggestionList
            suggestions={suggestions[kind]}
            ticked={new Set(selections.filter(({ accepted }) => accepted).map(({ code }) => code))}
            genesRead={variant.gene_count !== null}
          />
          <EarlierClassifications earlier={variant.earlier_classifications} open />
          <ClassDifferenceReason
            earlier={variant.earlier_classifications}
            shownClass={shownClass}
            nextClass={classification.classLabel}
            reason={differenceReason}
            onChange={setDifferenceReason}
          />
          <ClassifiedForFields
            gene={variant.gene}
            earlier={variant.earlier_classifications}
            nextClass={classification.classLabel}
            value={classifiedFor}
            onChange={setClassifiedFor}
          />

          <div className="cnv-sections-grid">
          {sections.map(([section, defs]) => (
            <div key={section} className="acmg-criteria-section">
              <p className="variant-card-section-title">
                {CNV_SECTION_TITLES[section] || `Section ${section}`}
              </p>
              {(sectionHints[section] ?? []).map((hint) => (
                <p key={hint} className="cnv-section-hint">
                  {hint}
                </p>
              ))}
              <div className="cnv-criteria-list">
                {defs.map((def) => {
                  const selection = selectionMap[def.code];
                  if (!selection) return null;
                  const adjustable = def.minPoints !== def.maxPoints;
                  const rangeLabel = adjustable
                    ? `allowed ${formatCnvPoints(def.minPoints)} … ${formatCnvPoints(def.maxPoints)}`
                    : `fixed ${formatCnvPoints(def.defaultPoints)}`;
                  const tipText = `${def.code} — ${def.name} (${rangeLabel})`;
                  // What a marked suggestion still asks of the evaluator: shown, never saved.
                  const asks = suggestions[kind].find((suggestion) => suggestion.code === def.code)?.asks;
                  return (
                    <div
                      key={def.code}
                      className={`cnv-criterion-row${selection.accepted ? ' cnv-criterion-row--active' : ''}${
                        adjustable ? '' : ' cnv-criterion-row--fixed'
                      }`}
                      onMouseEnter={showTip(tipText)}
                      onMouseLeave={hideTip}
                    >
                      <label className="analysis-checkbox cnv-criterion-main">
                        <input
                          type="checkbox"
                          checked={selection.accepted}
                          aria-label={`${def.code}: ${def.name}`}
                          onChange={(event) =>
                            updateSelection(def.code, { accepted: event.target.checked })
                          }
                        />
                        <span className="cnv-criterion-code">{def.code}</span>
                        {selection.autoSuggested ? (
                          <span
                            className="acmg-criterion-flag acmg-criterion-flag--consider"
                            aria-label="Auto-suggested"
                          >
                            ●
                          </span>
                        ) : null}
                      </label>
                      <CnvPointsInput
                        key={kind}
                        def={def}
                        points={selection.points}
                        title={rangeLabel}
                        onCommit={(points) => updateSelection(def.code, { points })}
                      />
                      <input
                        className="cnv-evidence-field"
                        placeholder="Note"
                        value={selection.evidence ?? ''}
                        onChange={(event) =>
                          updateSelection(def.code, { evidence: event.target.value })
                        }
                      />
                      {selection.accepted ? (
                        <PmidsInput
                          key={`${kind}-pmids`}
                          code={def.code}
                          pmids={selection.pmids}
                          onChange={(pmids) => updateSelection(def.code, { pmids })}
                        />
                      ) : null}
                      {asks ? <p className="cnv-section-hint">{asks}</p> : null}
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
          </div>
        </div>

        {readOnly ? <ReadOnlyNote /> : null}
        {brokenRulesNote ? (
          <div className="variant-workspace-feedback variant-workspace-feedback--warning" role="alert">
            {brokenRulesNote}
          </div>
        ) : null}
        <div className="variant-search-actions variant-review-modal-actions">
          <button type="button" className="button-secondary" onClick={dialog.requestClose}>
            Cancel
          </button>
          <button
            type="button"
            className="form-button"
            disabled={readOnly || isPending || brokenRulesNote !== null}
            title={readOnly ? READ_ONLY_HINT : (brokenRulesNote ?? undefined)}
            onClick={handleSave}
          >
            {isPending ? 'Saving…' : 'Save classification'}
          </button>
        </div>

        {tip ? (
          <div className="cnv-tooltip" style={{ top: tip.top, left: tip.left }} role="tooltip">
            {tip.text}
          </div>
        ) : null}
      </div>
    </div>
  );
}
