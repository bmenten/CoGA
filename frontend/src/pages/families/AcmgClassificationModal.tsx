import { useEffect, useMemo, useRef, useState } from 'react';
import { useModalDialog } from '../../lib/useModalDialog';
import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import {
  ACMG_CRITERIA_BY_CODE,
  buildInitialSelections,
  computeClassification,
  evaluateAcmg,
  evaluateMitoAcmg,
  exclusivePartners,
  earlierCriteriaOf,
  fitCappedCriteria,
  markSuggestions,
  offerEarlierCriteria,
  parentageFromSampleQc,
  type AcmgCriterionCode,
  type AcmgGeneContext,
  type AcmgSelection,
  type AcmgStrength,
  type AcmgVariantInput,
} from '../../lib/acmg';
import AcmgCriteriaGrid from './AcmgCriteriaGrid';
import AcmgEvidencePanel from './AcmgEvidencePanel';
import AcmgScaleBar from './AcmgScaleBar';
import ClassDifferenceReason from './ClassDifferenceReason';
import ClassifiedForFields from './ClassifiedForFields';
import { AcmgCriterionSourceFields } from './CriterionSources';
import EarlierClassifications from './EarlierClassifications';
import {
  buildLiteraturePubmedHref,
  buildSmallVariantExternalLinks,
  formatLocus,
  getReviewTagStyle,
  variantChangeForSearch,
} from './smallVariantResultUtils';
import type {
  AcmgReviewPayload,
  FamilyMember,
  SmallVariant,
  SmallVariantGenotype,
  SmallVariantReviewSavePayload,
  SmallVariantTagDefinition,
} from './smallVariantTypes';
import {
  ACMG_AUTO_MANAGED_TAG_KEYS,
  ACMG_VUS_TIER_TAG_BY_TIER,
  getTagDefinitionMap,
  normalizeReviewClassification,
  normalizeTagKeys,
  sortTagDefinitions,
  tagDefinitionLabel,
} from './smallVariantTags';
import { variantFamilyCalls } from './variantFamilyCalls';
import type { AcmgFamilyContext } from '../../lib/acmg';
import { apiPath } from '../../lib/apiPath';
import { ANALYSIS_PARAM, pregnancyOf } from '../../lib/familyAnalyses';
import type { ApiFamilyRelationship, ApiSampleIntegrityQc } from '../../lib/apiTypes';
import type {
  ClassifiedFor,
  FamilyGenePhenotypeScoreOut,
  GeneProfileOut,
  HpoAnnotationOut,
} from '../../lib/apiSchema.generated';
import QueryFailure from '../../components/QueryFailure';
import ReadOnlyNote from '../../components/ReadOnlyNote';
import { READ_ONLY_HINT, useFamilyReadOnly } from '../../lib/familyAccess';

// The variant the modal classifies: the fields it reads, a SmallVariant's. The small-variant
// lists hand it their variants; the mtDNA page an MT variant adapted to them. The optional
// fields are shown as evidence beside the criteria (AcmgEvidencePanel) where the variant has them.
export type AcmgModalVariant = AcmgVariantInput &
  Pick<
    SmallVariant,
    | 'id'
    | 'chr'
    | 'start'
    | 'end'
    | 'type'
    | 'ref'
    | 'alt'
    | 'rsid'
    | 'gene'
    | 'gene_id'
    | 'hgvsc'
    | 'hgvsp'
    | 'effect'
    | 'review'
    | 'priority'
    | 'mito'
  > & {
    genotypes: Pick<SmallVariantGenotype, 'sample' | 'gt' | 'dp' | 'ad'>[];
    // A multi-allelic record's: the ALT the annotation the criteria read is of.
    alt_allele?: SmallVariant['alt_allele'];
  } & Partial<
    Pick<
      SmallVariant,
      | 'transcript_id'
      | 'canonical'
      | 'mane_select'
      | 'mane_plus_clinical'
      | 'exon'
      | 'intron'
      | 'lof_filter'
      | 'gene_pli'
      | 'cadd_phred'
      | 'sift'
      | 'polyphen'
      | 'spliceai_ds_ag'
      | 'spliceai_ds_al'
      | 'spliceai_ds_dg'
      | 'spliceai_ds_dl'
      | 'spliceai_dp_ag'
      | 'spliceai_dp_al'
      | 'spliceai_dp_dg'
      | 'spliceai_dp_dl'
      | 'alpha_missense_pathogenicity'
      | 'internal_cohort'
      | 'earlier_classifications'
    >
  >;

type AcmgClassificationModalProps = {
  familyId?: string;
  projectId?: string;
  variant: AcmgModalVariant;
  members?: FamilyMember[];
  // The family's pedigree links: PS2/PM6 compare the proband with the parents linked here.
  relationships?: ApiFamilyRelationship[];
  tagDefinitions?: SmallVariantTagDefinition[];
  speciesName?: string;
  assemblyName?: string;
  assemblyVersion?: string;
  onClose: () => void;
  onSave: (payload: SmallVariantReviewSavePayload) => Promise<void>;
  isPending?: boolean;
  errorMessage?: string | null;
};

type HpoAnnotationLite = Pick<HpoAnnotationOut, 'sample_id' | 'hpo_id' | 'label' | 'status'>;

// Stable empty defaults — fresh `[]` literals as render-time defaults would change
// identity every render and retrigger the seeding effect in an infinite loop.
const EMPTY_MEMBERS: FamilyMember[] = [];
const EMPTY_RELATIONSHIPS: ApiFamilyRelationship[] = [];
const EMPTY_HPO: HpoAnnotationLite[] = [];
const EMPTY_TAGS: SmallVariantTagDefinition[] = [];

// GET /genes/profile, read for gene-level ACMG context: its `extra`, which the backend serves as
// an open object, holds what the gene reference sync wrote.
type GeneProfileResponse = GeneProfileOut & {
  extra: {
    gencc_assertions?: Array<{ moi_title?: string | null }>;
    hpo_terms?: Array<{ hpo_id?: string | null }>;
  };
};

function toGeneContext(profile: GeneProfileResponse | undefined): AcmgGeneContext | undefined {
  if (!profile?.extra) return undefined;
  const extra = profile.extra;
  return {
    dosage: profile.dosage,
    modesOfInheritance: (extra.gencc_assertions ?? [])
      .map((a) => a.moi_title)
      .filter((value): value is string => Boolean(value)),
    geneHpoIds: (extra.hpo_terms ?? [])
      .map((t) => t.hpo_id)
      .filter((value): value is string => Boolean(value)),
  };
}

function savedSelections(payload: AcmgReviewPayload | null | undefined): AcmgSelection[] {
  if (!payload?.criteria) return [];
  return payload.criteria
    .filter((c) => ACMG_CRITERIA_BY_CODE[c.code as AcmgCriterionCode])
    .map((c) => ({
      code: c.code as AcmgCriterionCode,
      accepted: c.accepted,
      strength: c.strength as AcmgStrength,
      evidence: c.evidence ?? undefined,
      note: c.note ?? undefined,
      pmids: c.pmids,
      autoSuggested: c.auto_suggested,
    }));
}

const selectionsByCode = (selections: AcmgSelection[]): Record<string, AcmgSelection> =>
  Object.fromEntries(selections.map((selection) => [selection.code, selection]));

export default function AcmgClassificationModal({
  familyId,
  projectId,
  variant,
  members = EMPTY_MEMBERS,
  relationships = EMPTY_RELATIONSHIPS,
  tagDefinitions = EMPTY_TAGS,
  speciesName,
  assemblyName,
  assemblyVersion,
  onClose,
  onSave,
  isPending = false,
  errorMessage = null,
}: AcmgClassificationModalProps) {
  // A reader in the family's projects sees the review but cannot change it.
  const readOnly = useFamilyReadOnly();
  // Working selection state keyed by criterion code. A criterion absent from the
  // map renders as an unaccepted default; toggling/strength-editing upserts it.
  const [selections, setSelections] = useState<Record<string, AcmgSelection>>({});
  const [note, setNote] = useState('');
  const [differenceReason, setDifferenceReason] = useState('');
  const [classifiedFor, setClassifiedFor] = useState<ClassifiedFor | null>(null);
  // Manually-managed review tags (collaboration / custom / secondary finding).
  // The computed acmg_class_* tag is derived from the criteria and excluded here.
  const [reviewTags, setReviewTags] = useState<string[]>([]);

  // Seed the analyst's editable state (selections/note/tags) once per variant and
  // keep refining it while the async gene-profile / HPO context resolves — but STOP the
  // moment the analyst edits anything, so a late-arriving query never wipes their
  // in-progress work.
  const seededVariantKey = useRef<string | null>(null);
  const analystEdited = useRef(false);
  const markEdited = () => {
    analystEdited.current = true;
  };

  const tagMap = useMemo(() => getTagDefinitionMap(tagDefinitions), [tagDefinitions]);
  // Tags the analyst can toggle by hand — everything except the auto-managed
  // ACMG class tags, which the selected criteria own. A deleted tag is listed only for a
  // review that holds it, marked, so it can be removed; it is added to no review.
  const heldTags = variant.review?.tags;
  const editableTagDefinitions = useMemo(() => {
    const autoKeys = ACMG_AUTO_MANAGED_TAG_KEYS as readonly string[];
    const held = new Set(heldTags ?? []);
    return sortTagDefinitions(tagDefinitions).filter(
      (def) => !autoKeys.includes(def.key) && (def.is_active !== false || held.has(def.key)),
    );
  }, [tagDefinitions, heldTags]);
  const toggleReviewTag = (tagKey: string) => {
    markEdited();
    setReviewTags((current) =>
      current.includes(tagKey)
        ? current.filter((key) => key !== tagKey)
        : [...current, tagKey],
    );
  };

  const geneSymbol = variant.gene?.trim();
  const {
    data: geneProfile,
    isLoading: geneProfileLoading,
    isError: geneProfileFailed,
    error: geneProfileError,
    refetch: refetchGeneProfile,
  } = useQuery<GeneProfileResponse>({
    queryKey: ['acmg-gene-profile', geneSymbol, familyId, projectId],
    enabled: Boolean(geneSymbol),
    queryFn: async () => {
      const response = await api.get('/genes/profile', {
        params: { symbol: geneSymbol, family_id: familyId, project_id: projectId },
      });
      return response.data as GeneProfileResponse;
    },
  });

  // A failed profile is unknown, not a gene without a LOF mechanism or HPO terms: the
  // criteria that read it say "not assessed".
  const geneContext = useMemo<AcmgGeneContext | undefined>(
    () => (geneProfileFailed ? { unavailable: true } : toGeneContext(geneProfile)),
    [geneProfile, geneProfileFailed],
  );

  // Patient HPO terms (proband's "present" annotations) for PP4 and the PubMed link.
  const {
    data: hpoData,
    isLoading: hpoLoading,
    isError: hpoFailed,
    error: hpoError,
    refetch: refetchHpo,
  } = useQuery<HpoAnnotationLite[]>({
    // The family page's and the report's query, so an HPO edit reaches PP4 as it reaches them.
    queryKey: ['family', familyId, 'hpo'],
    enabled: Boolean(familyId),
    queryFn: async () => {
      const response = await api.get(apiPath`/families/${familyId}/hpo`);
      return response.data as HpoAnnotationOut[];
    },
  });

  // The Sample QC's parentage checks: a de novo variant is PS2 where they confirm the
  // proband's parents, PM6 where they do not. The Sample QC page's query, so either page's
  // load serves the other.
  // The Sample QC of the pregnancy the page reads, of a family that holds one per pregnancy: the
  // page names it (its URL's analysis), and a family of several is checked one at a time.
  const pageAnalysis = new URLSearchParams(window.location.search).get(ANALYSIS_PARAM);
  const qcPregnancy = pregnancyOf(pageAnalysis) !== null ? pageAnalysis : null;
  const {
    data: sampleQc,
    isLoading: sampleQcLoading,
    isError: sampleQcFailed,
    error: sampleQcError,
    refetch: refetchSampleQc,
  } = useQuery<ApiSampleIntegrityQc>({
    queryKey: ['family', familyId, 'sample-integrity-qc', qcPregnancy],
    enabled: Boolean(familyId),
    queryFn: async () => {
      const response = await api.get(apiPath`/families/${familyId}/qc/sample-integrity`, {
        params: qcPregnancy ? { [ANALYSIS_PARAM]: qcPregnancy } : undefined,
      });
      return response.data as ApiSampleIntegrityQc;
    },
  });

  // The gene's phenotype score in this family, for a variant no phenotype-prioritised ranking
  // scored: PP4 and the phenotype part of the de novo points read it.
  const rankedPhenotypeScore = variant.priority?.phenotype_score ?? null;
  const {
    data: genePhenotypeScore,
    isLoading: genePhenotypeScoreLoading,
    isError: genePhenotypeScoreFailed,
    error: genePhenotypeScoreError,
    refetch: refetchGenePhenotypeScore,
  } = useQuery<FamilyGenePhenotypeScoreOut>({
    queryKey: ['acmg-gene-phenotype-score', familyId, geneSymbol],
    enabled: Boolean(familyId && geneSymbol) && rankedPhenotypeScore === null,
    queryFn: async () => {
      const response = await api.get(apiPath`/families/${familyId}/gene-phenotype-score`, {
        params: { symbol: geneSymbol },
      });
      return response.data as FamilyGenePhenotypeScoreOut;
    },
  });

  // Until each lookup has loaded or failed, CoGA does not know what it suggests: a de novo variant
  // is PM6 while the Sample QC loads, and PS2 once it confirms the parents.
  const lookupsLoading = geneProfileLoading || hpoLoading || sampleQcLoading || genePhenotypeScoreLoading;

  const probandSampleId = useMemo(() => {
    const proband =
      members.find((m) => (m.role ?? '').toLowerCase() === 'proband') ??
      members.find((m) => m.affected);
    return proband?.sample_id;
  }, [members]);

  // Trio / segregation context. Two samples of one person resolve to one person across de novo,
  // parentage, cosegregation, and HPO.
  const familyCalls = useMemo(
    () => variantFamilyCalls(variant, members, relationships),
    [variant, members, relationships],
  );
  const { personOf } = familyCalls;

  const probandHpo = useMemo(() => {
    const probandPerson = probandSampleId ? (personOf[probandSampleId] ?? probandSampleId) : undefined;
    const present = (hpoData ?? EMPTY_HPO).filter(
      (a) =>
        a.status === 'present' &&
        (!probandPerson || (personOf[a.sample_id] ?? a.sample_id) === probandPerson),
    );
    return {
      ids: Array.from(new Set(present.map((a) => a.hpo_id))),
      labels: Array.from(new Set(present.map((a) => a.label).filter(Boolean))),
      unavailable: hpoFailed,
    };
  }, [hpoData, probandSampleId, personOf, hpoFailed]);

  const parentage = useMemo(
    () => (sampleQc && probandSampleId ? parentageFromSampleQc(probandSampleId, sampleQc, personOf) : undefined),
    [sampleQc, probandSampleId, personOf],
  );
  const familyContext = useMemo<AcmgFamilyContext>(
    () => ({ ...familyCalls, parentage, parentageUnavailable: sampleQcFailed }),
    [familyCalls, parentage, sampleQcFailed],
  );

  // External resource links (reuse the variant-card builder) + a smart PubMed search.
  const resourceLinks = useMemo(() => {
    const base = buildSmallVariantExternalLinks({ variant, speciesName, assemblyName, assemblyVersion });
    const wanted = ['gnomAD', 'ClinVar', 'DECIPHER'];
    const links = wanted
      .map((label) => base.find((entry) => entry.label === label))
      .filter((entry): entry is { label: string; href: string } => Boolean(entry));
    const pubmed = buildLiteraturePubmedHref({
      gene: variant.gene || variant.gene_id,
      proteinChange: variantChangeForSearch(variant),
      hpoLabels: probandHpo.labels,
    });
    if (pubmed) {
      links.push({
        label: probandHpo.labels.length ? 'PubMed (gene + HPO)' : 'PubMed (gene)',
        href: pubmed,
      });
    }
    return links;
  }, [variant, speciesName, assemblyName, assemblyVersion, probandHpo.labels]);

  // The criteria about the variant itself that CoGA's other reviews of it applied: offered
  // unchecked, for the analyst to confirm.
  const usedBefore = useMemo(
    () => earlierCriteriaOf(variant.earlier_classifications?.reviews ?? []),
    [variant.earlier_classifications],
  );

  // What CoGA suggests now, from what has loaded.
  const suggestions = useMemo(() => {
    // PP4 and the de novo points read the gene's phenotype score: the ranking's where
    // prioritisation scored the variant, else the family's score for the gene (otherwise PP4
    // falls back to HPO overlap and the de novo strength is left to the analyst).
    const phenotypeContext = {
      probandHpoIds: probandHpo.ids,
      probandHpoUnavailable: probandHpo.unavailable,
      phenotypeScore: rankedPhenotypeScore ?? genePhenotypeScore?.score ?? null,
      phenotypeMatches:
        rankedPhenotypeScore !== null ? variant.priority?.phenotype_matches : genePhenotypeScore?.matched,
    };
    // Mitochondrial variants use the mt-specific evaluator (McCormick 2020).
    return variant.chr === 'MT' && variant.mito
      ? evaluateMitoAcmg(variant, variant.mito, geneContext, phenotypeContext)
      : evaluateAcmg(variant, geneContext, phenotypeContext, familyContext);
  }, [variant, geneContext, familyContext, probandHpo, rankedPhenotypeScore, genePhenotypeScore]);
  const saved = useMemo(() => savedSelections(variant.review?.acmg), [variant.review?.acmg]);

  // (Re)seed selections when the variant changes or gene/HPO context arrives — but only
  // until the analyst edits this variant (see the refs above), so late-resolving
  // gene/HPO queries refine the suggestions without discarding in-progress work.
  // A saved classification keeps the marks it was saved with until every lookup has settled, and
  // is then marked by what CoGA suggests now. That changes no decision, so an edit does not stop it.
  useEffect(() => {
    if (variant.id !== seededVariantKey.current) {
      // A different variant is being classified: reset the edit guard and (re)seed.
      seededVariantKey.current = variant.id;
      analystEdited.current = false;
    } else if (analystEdited.current) {
      if (saved.length && !lookupsLoading) {
        setSelections((current) => selectionsByCode(markSuggestions(Object.values(current), suggestions)));
      }
      return;
    }
    const initial = saved.length && lookupsLoading ? saved : buildInitialSelections(suggestions, saved);
    setSelections(selectionsByCode(offerEarlierCriteria(initial, usedBefore, saved)));
    setNote(variant.review?.note ?? '');
    setClassifiedFor(variant.review?.classified_for ?? null);
    const autoKeys = ACMG_AUTO_MANAGED_TAG_KEYS as readonly string[];
    setReviewTags((variant.review?.tags ?? []).filter((tag) => !autoKeys.includes(tag)));
  }, [variant, saved, suggestions, lookupsLoading, usedBefore]);

  const selectionList = useMemo(() => Object.values(selections), [selections]);
  const classification = useMemo(() => computeClassification(selectionList), [selectionList]);
  // The class the save gives the variant: none without a checked criterion.
  const nextClass = selectionList.some((selection) => selection.accepted) ? classification.label : '';

  // Checking a criterion unchecks the ones never applied together with it
  // (EXCLUSIVE_CRITERIA): PS2 unchecks PM6, PM6 unchecks PS2. Checking or strengthening one of a
  // capped group (CAPPED_CRITERIA) lowers the others to fit, or unchecks them: PM1 and PP3
  // together count at most Strong.
  const upsert = (code: AcmgCriterionCode, patch: Partial<AcmgSelection>) => {
    markEdited();
    setSelections((current) => {
      const def = ACMG_CRITERIA_BY_CODE[code];
      const existing =
        current[code] ??
        ({
          code,
          accepted: false,
          strength: def.defaultStrength,
          autoSuggested: false,
        } satisfies AcmgSelection);
      const next = { ...current, [code]: { ...existing, ...patch } };
      if (patch.accepted) {
        for (const partner of exclusivePartners(code)) {
          const held = next[partner.code];
          if (held?.accepted) next[partner.code] = { ...held, accepted: false };
        }
      }
      if (!next[code].accepted) return next;
      return selectionsByCode(fitCappedCriteria(Object.values(next), code));
    });
  };

  const handleSave = async () => {
    // A criterion the saved classification holds stays in it: one the analyst left or unchecked is
    // their decision, whether or not CoGA still suggests it.
    const savedCodes = new Set(saved.map((s) => s.code));
    const criteria = selectionList
      .filter((s) => s.accepted || s.autoSuggested || savedCodes.has(s.code))
      .map((s) => ({
        code: s.code,
        strength: s.strength,
        accepted: s.accepted,
        evidence: s.evidence ?? null,
        // What a criterion rests on is kept with the criteria the analyst applied alone.
        note: (s.accepted && s.note?.trim()) || null,
        pmids: s.accepted ? (s.pmids ?? []) : [],
        auto_suggested: s.autoSuggested,
      }));

    const acmg: AcmgReviewPayload = {
      criteria,
      point_total: classification.points,
      classification: classification.label,
      vus_tier: classification.vusTier,
    };

    // Reflect the computed class in the review tags so variant cards and summaries
    // pick it up — combine the analyst's manually-toggled tags with the computed
    // acmg_class_* tag and, for a VUS, the matching acmg_vus_* tier tag (the manual
    // set already excludes any auto-managed ACMG tag).
    const autoTags = classification.vusTier
      ? [classification.classKey, ACMG_VUS_TIER_TAG_BY_TIER[classification.vusTier]]
      : [classification.classKey];
    const tags = nextClass
      ? normalizeTagKeys([...reviewTags, ...autoTags])
      : normalizeTagKeys(reviewTags);

    const payload: SmallVariantReviewSavePayload = {
      classification: nextClass || undefined,
      class_difference_reason: differenceReason.trim() || undefined,
      classified_for: classifiedFor,
      tags,
      note: note.trim() || undefined,
      acmg,
    };

    try {
      await onSave(payload);
    } catch {
      // Parent keeps the dialog open and surfaces the error.
    }
  };

  // Escape, focus trap, and a check before unsaved input is discarded.
  const dialog = useModalDialog({
    onClose,
    discardMessage: 'Discard your unsaved changes to this ACMG classification?',
  });

  return (
    <div className="modal-backdrop" role="presentation" {...dialog.backdropProps}>
      <div
        className="modal-surface surface-card variant-review-modal acmg-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="acmg-classification-title"
        ref={dialog.dialogRef}
        tabIndex={-1}
        {...dialog.surfaceProps}
      >
        <div className="variant-review-modal-header">
          <div className="variant-review-modal-summary">
            <p className="page-kicker">ACMG classification</p>
            <h2 id="acmg-classification-title" className="catalog-card-title">
              {variant.gene || variant.gene_id || 'Intergenic variant'}
            </h2>
            <p className="variant-review-modal-subtitle">
              {formatLocus(variant)} · {variant.hgvsp || variant.hgvsc || variant.effect || variant.type}
            </p>
            {variant.alt_allele ? (
              // A multi-allelic record (ALT G,T): the consequence, frequencies and scores the
              // criteria read are those of one of its alleles.
              <p className="variant-review-modal-subtitle" role="note">
                Multi-allelic record: the pre-evaluation reads the annotation of ALT {variant.alt_allele}.
              </p>
            ) : null}
            {resourceLinks.length ? (
              <div className="acmg-resource-links">
                {resourceLinks.map((link) => (
                  <a
                    key={link.label}
                    href={link.href}
                    target="_blank"
                    rel="noreferrer"
                    className="acmg-resource-link"
                  >
                    {link.label}
                  </a>
                ))}
              </div>
            ) : null}
          </div>
          <button type="button" className="button-secondary" onClick={dialog.requestClose}>
            Close
          </button>
        </div>

        <div className="variant-review-modal-body acmg-modal-body">
          {/* A lookup that failed changes the suggestions: say which, and why. */}
          {geneProfileFailed ? (
            <QueryFailure
              what={`the gene profile of ${geneSymbol}`}
              error={geneProfileError}
              onRetry={() => void refetchGeneProfile()}
              consequence="PVS1, BS2 and PP4 are not assessed from it: review them by hand."
            />
          ) : null}
          {hpoFailed ? (
            <QueryFailure
              what="the family's HPO terms"
              error={hpoError}
              onRetry={() => void refetchHpo()}
              consequence="PP4 is not assessed from them: review the phenotype match by hand."
            />
          ) : null}
          {sampleQcFailed ? (
            <QueryFailure
              what="the family's Sample QC"
              error={sampleQcError}
              onRetry={() => void refetchSampleQc()}
              consequence="Parentage is not confirmed from it, so a de novo variant is offered as PM6: use PS2 only where parentage is confirmed."
            />
          ) : null}
          {genePhenotypeScoreFailed ? (
            <QueryFailure
              what={`the phenotype score of ${geneSymbol}`}
              error={genePhenotypeScoreError}
              onRetry={() => void refetchGenePhenotypeScore()}
              consequence="The phenotype part of PP4 and of the de novo strength is not assessed from it: review it by hand."
            />
          ) : null}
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
              The ACMG classification stored for this variant could not be read, so its criteria are not
              shown below. Saving replaces it with what you select here.
            </div>
          ) : null}

          <AcmgScaleBar classification={classification} />

          <p className="acmg-modal-disclaimer">
            Auto-evaluated from the variant, trio and gene data:
            <span className="acmg-key acmg-key--applied"> checked</span> = data supports it,
            <span className="acmg-key acmg-key--consider"> ●</span> = consider,
            <span className="acmg-key acmg-key--before"> ↺</span> = used before for this variant,
            <span className="acmg-key acmg-key--against"> ✕</span> = data argues against,
            <span className="acmg-key acmg-key--na"> n/a</span> = unlikely for this variant type,
            <span className="acmg-key acmg-key--excluded"> ⊘</span> = not combined with a checked criterion
            (checking it unchecks the other; PM1 and PP3 together count at most Strong).
            All of them can be overridden; hover a criterion for its evidence.
          </p>

          <EarlierClassifications earlier={variant.earlier_classifications} open />

          <AcmgEvidencePanel
            variant={variant}
            geneContext={geneContext}
            familyContext={familyContext}
            probandHpoLabels={probandHpo.labels}
            probandHpoUnavailable={probandHpo.unavailable}
            genePhenotypeScore={rankedPhenotypeScore === null ? genePhenotypeScore : undefined}
          />

          <AcmgCriteriaGrid selections={selections} usedBefore={usedBefore} onToggle={upsert} />
          <AcmgCriterionSourceFields key={variant.id} selections={selections} onChange={upsert} />
          <ClassifiedForFields
            gene={variant.gene}
            earlier={variant.earlier_classifications}
            nextClass={nextClass}
            value={classifiedFor}
            onChange={(value) => {
              markEdited();
              setClassifiedFor(value);
            }}
          />

          {editableTagDefinitions.length ? (
            <div className="acmg-modal-tags">
              <p className="acmg-modal-tags-label">Review tags</p>
              <p className="acmg-modal-tags-hint">
                Adjust the variant&rsquo;s review tags — selected tags appear filled. The ACMG class
                tag is set automatically from the criteria above.
              </p>
              <div className="acmg-modal-tags-list">
                {editableTagDefinitions.map((def) => {
                  const active = reviewTags.includes(def.key);
                  return (
                    <button
                      key={def.key}
                      type="button"
                      className={`acmg-tag-toggle${active ? ' acmg-tag-toggle--active' : ''}`}
                      style={active ? getReviewTagStyle(def.key, tagMap) : undefined}
                      aria-pressed={active}
                      title={def.description ?? undefined}
                      onClick={() => toggleReviewTag(def.key)}
                    >
                      {tagDefinitionLabel(def)}
                    </button>
                  );
                })}
              </div>
            </div>
          ) : null}

          <textarea
            className="variant-review-textarea"
            value={note}
            onChange={(event) => {
              markEdited();
              setNote(event.target.value);
            }}
            rows={3}
            placeholder="Classification rationale / note"
          />
          <ClassDifferenceReason
            earlier={variant.earlier_classifications}
            shownClass={normalizeReviewClassification(variant.review?.classification, variant.review?.tags)}
            nextClass={nextClass}
            reason={differenceReason}
            onChange={(reason) => {
              markEdited();
              setDifferenceReason(reason);
            }}
          />
        </div>

        {readOnly ? <ReadOnlyNote /> : null}
        <div className="variant-search-actions variant-review-modal-actions">
          <button
            type="button"
            className="button-secondary"
            onClick={() => {
              markEdited();
              setSelections({});
            }}
          >
            Clear all
          </button>
          <button
            type="button"
            className="form-button"
            onClick={() => {
              void handleSave();
            }}
            disabled={readOnly || isPending}
            title={readOnly ? READ_ONLY_HINT : undefined}
          >
            {isPending ? 'Saving…' : 'Save classification'}
          </button>
        </div>
      </div>
    </div>
  );
}
