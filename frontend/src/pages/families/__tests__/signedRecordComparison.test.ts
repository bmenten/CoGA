import { describe, expect, it } from 'vitest';

import type {
  CniptFindingGenesOut,
  CnvDosageOut,
  CoupleFindingOut,
  ReportSnapshot,
  SnapshotKnownPathogenic,
  SnapshotKnownPathogenicVariant,
  SnapshotMarkedSearch,
  SnapshotReportedVariant,
  SnapshotVariantDescriptions,
} from '../../../lib/apiSchema.generated';
import { segmentalLoss } from '../../../test/cniptFinding';
import { knownPathogenic } from '../../../test/knownPathogenic';
import { markedSearch } from '../../../test/markedSearch';
import { pgtConclusion } from '../../../test/pgtAnalysis';
import {
  SIGNED_PGT_ANALYSIS,
  SIGNED_PGT_INDICATION,
  structuralDriftEntry,
  structuralEvidence,
} from '../../../test/signedAnalysisFixture';
import { cnvDosage } from '../../../test/variants';
import {
  describePartChange,
  FINDING_REVIEW_PARTS,
  signedVersionChanges,
  SMALL_VARIANT_PARTS,
  STRUCTURAL_VARIANT_PARTS,
} from '../signedRecordComparison';
import { CNIPT, COMPLETE_SNAPSHOT, COUPLE } from './fixtures/completeSnapshot';

// Two signed versions of one analysis, compared from their frozen records alone (REQ-TRACE-028).

const [LIKELY, UNCERTAIN] = COMPLETE_SNAPSHOT.reported_variants;
const [DELETION] = COMPLETE_SNAPSHOT.reported_structural_variants;
const [HTT] = COMPLETE_SNAPSHOT.repeat_expansion_reviews;
const [SMN1] = COMPLETE_SNAPSHOT.paraphase_reviews;

/** The complete record as another version of its analysis holds it. */
const version = (overrides: Partial<ReportSnapshot>): ReportSnapshot => ({
  ...structuredClone(COMPLETE_SNAPSHOT),
  ...overrides,
});
const changes = (from: Partial<ReportSnapshot>, to: Partial<ReportSnapshot>) =>
  signedVersionChanges(version(from), version(to));
/** The words of each changed part of the one finding that differs. */
const partsOf = (from: Partial<ReportSnapshot>, to: Partial<ReportSnapshot>): string[] => {
  const { findings } = changes(from, to);
  expect(findings).toHaveLength(1);
  return findings[0].parts.map(describePartChange);
};
const reported = (overrides: Partial<SnapshotReportedVariant>): Partial<ReportSnapshot> => ({
  reported_variants: [{ ...LIKELY, ...overrides }, UNCERTAIN],
});

describe('signedVersionChanges', () => {
  it('finds nothing in two records of the same content, whoever signed them, when and why', () => {
    expect(
      changes(
        {},
        {
          version: 3,
          generated_at: '2026-12-01T10:00:00+00:00',
          signed_out_by: 'another-signer',
          amendment: { version: 2, report_code: null, category: 'other', reason: 'Signed again.' },
          acknowledged_qc: false,
          qc_acknowledgement_reason: null,
          software: { version: '0.2.0', git_sha: 'def5678' },
        },
      ),
    ).toEqual({ outcome: null, findings: [], sections: '' });
  });

  it('gives another outcome before and after, with its reason', () => {
    const { outcome } = changes(
      { outcome: { code: 'finding', label: 'Reportable finding', contradicted_by: [], reason: null } },
      { outcome: { code: 'inconclusive', label: 'Inconclusive', contradicted_by: [], reason: 'Too little DNA.' } },
    );
    expect(outcome && describePartChange(outcome)).toBe('Outcome: Reportable finding → Inconclusive — Too little DNA.');
  });

  it('names a variant added to the report and one no longer in it, with the class of each', () => {
    const { findings } = changes({ reported_variants: [LIKELY] }, { reported_variants: [UNCERTAIN] });
    expect(findings.map(({ change, key, shownClass, parts }) => ({ change, key, shownClass, parts }))).toEqual([
      { change: 'added', key: '2-200-C-T', shownClass: 'VUS - class 3', parts: [] },
      { change: 'removed', key: '17-43000000-A-G', shownClass: 'Likely pathogenic - class 4', parts: [] },
    ]);
  });

  it('gives each changed part of a small variant’s review before and after', () => {
    expect(
      partsOf(
        reported({}),
        reported({
          class_shown: 'Pathogenic - class 5',
          classification: 'Pathogenic - class 5',
          acmg_class: 'acmg_class_5',
          classified_for: { condition: 'Synthetic disorder 2', condition_id: null, inheritance: 'AR' },
          acmg: {
            criteria: [
              { code: 'PS3', strength: 'strong', accepted: true },
              { code: 'PM2', strength: 'supporting', accepted: true },
            ],
            point_total: 10,
            classification: 'Pathogenic - class 5',
          },
          compound_het: {
            partner_variant_ids: ['2-200-C-T'],
            gene: 'GENE1',
            classification: null,
            tags: ['report'],
            note: null,
            phase_status: 'trans',
          },
          tags: ['acmg_class_5', 'report'],
          note: null,
          classified_by: 'analyst',
          classified_at: '2026-12-01T09:00:00+00:00',
          evidence_snapshot: null,
        }),
      ),
    ).toEqual([
      'Class: Likely pathogenic - class 4 → Pathogenic - class 5',
      'Condition: Synthetic disorder 1 (MONDO:0000001), autosomal dominant → Synthetic disorder 2, autosomal recessive',
      'ACMG scoring: PS3 (Strong), 6 points → PS3 (Strong), PM2 (Supporting), 10 points',
      expect.stringMatching(/^Compound-het pair: none → Reported through its compound-het pair review: paired with 2-200-C-T in GENE1/),
      'Tags: acmg_class_4, report → acmg_class_5, report',
      'Note: “Signed interpretation.” → none',
      'Classified by: not recorded → analyst, 2026-12-01 09:00 UTC',
      'Evidence frozen when classified: changed',
    ]);
  });

  it('says that a scoring’s details changed when its words read the same', () => {
    const [ps3, ...others] = LIKELY.acmg!.criteria!;
    expect(
      partsOf(reported({}), reported({ acmg: { ...LIKELY.acmg, criteria: [{ ...ps3, note: 'Another note.' }, ...others] } })),
    ).toEqual(['ACMG scoring: PS3 (Strong), 6 points; its details changed']);
  });

  it('gives a structural variant’s CNV scoring before and after', () => {
    expect(
      partsOf(
        {},
        { reported_structural_variants: [{ ...DELETION, cnv_class: null, cnv_point_total: null, cnv_acmg: null }] },
      ),
    ).toEqual(['Class: Not classified; its details changed', 'CNV scoring: 2A (+1.00), +1.00 points → none']);
  });

  it('gives a repeat or Paraphase review’s changes, and whether it is on the report', () => {
    const { findings } = changes(
      { paraphase_reviews: [] },
      {
        repeat_expansion_reviews: [
          { ...HTT, classification: 'normal', classification_label: 'Normal', tags: [], reported: false, note: null },
        ],
      },
    );
    expect(findings.map(({ change, name }) => `${change}: ${name}`)).toEqual([
      `changed: ${HTT.evidence_snapshot?.evidence.gene}, repeat locus (not on the report)`,
      'added: SMN1, Paraphase region (not on the report)',
    ]);
    expect(findings[0].parts.map(describePartChange)).toEqual([
      'Class: Pathogenic → Normal',
      'Tags: report → none',
      'Note: “Reviewed.” → none',
    ]);
    expect(partsOf({}, { paraphase_reviews: [{ ...SMN1, drift: { status: 'unchanged', changes: [] } }] })).toEqual([
      'Calls at sign-out: its calls changed since the review → unchanged since the review',
    ]);
  });

  it('names a variant by its description, from the version that holds it', () => {
    const descriptions = COMPLETE_SNAPSHOT.variant_descriptions as SnapshotVariantDescriptions;
    const [small] = descriptions.small;
    const [structural] = descriptions.structural;
    const { findings } = changes(
      {
        variant_descriptions: {
          small: [{ ...small, variant_id: LIKELY.variant_id, gene: 'GENE1', hgvsc: 'c.10A>G', hgvsp: null, consequence: null }],
          structural: [{ ...structural, variant_id: DELETION.variant_id }],
        },
      },
      { reported_variants: [UNCERTAIN], reported_structural_variants: [], variant_descriptions: { unavailable: 'Not read.' } },
    );
    expect(findings.map(({ change, name }) => `${change}: ${name}`)).toEqual([
      `removed: GENE1 c.10A>G · ${LIKELY.variant_id}`,
      expect.stringMatching(/^removed: Deletion/),
    ]);
  });

  it('names every other section that differs, with the PGT indications whose results do', () => {
    const [first, second] = [SIGNED_PGT_INDICATION, { ...SIGNED_PGT_INDICATION, position: 2, label: 'Disorder B' }];
    const { findings, sections } = changes(
      { pgt_analysis: { ...SIGNED_PGT_ANALYSIS, indications: [first, second] } },
      {
        request_id: 'REQ-2',
        gene_panels: { unavailable: 'Not read.' },
        pgt_analysis: { ...SIGNED_PGT_ANALYSIS, indications: [first, { ...second, label: 'Disorder C' }] },
      },
    );
    expect(findings).toEqual([]);
    expect(sections).toBe('request number, gene panels applied and PGT embryo results (at indication 2)');
  });

  it('names an indication whose causal variants or carrier tests differ', () => {
    const [mother, ...others] = [...SIGNED_PGT_INDICATION.members].reverse();
    for (const changed of [
      { causal_variants: [] },
      { members: [...others, { ...mother, carrier_test: { variants: [1], report: 'R-1' } }] },
      { carrier_tests_of: ['MOTHER'] },
    ]) {
      expect(
        changes(
          { pgt_analysis: { ...SIGNED_PGT_ANALYSIS, indications: [SIGNED_PGT_INDICATION] } },
          { pgt_analysis: { ...SIGNED_PGT_ANALYSIS, indications: [{ ...SIGNED_PGT_INDICATION, ...changed }] } },
        ).sections,
      ).toBe('PGT embryo results (at indication 1)');
    }
  });

  it('names the embryos’ gains and losses that differ, beside an indication whose results do', () => {
    const signed = { pgt_analysis: SIGNED_PGT_ANALYSIS };
    const copy_number = { unavailable: 'Not read.' };
    expect(changes(signed, { pgt_analysis: { ...SIGNED_PGT_ANALYSIS, copy_number } }).sections).toBe(
      'PGT embryo results (copy number)',
    );
    const indications = [{ ...SIGNED_PGT_INDICATION, label: 'Disorder C' }];
    expect(changes(signed, { pgt_analysis: { ...SIGNED_PGT_ANALYSIS, indications, copy_number } }).sections).toBe(
      'PGT embryo results (at indication 1; copy number)',
    );
  });

  it('names what the analyst concluded otherwise of an embryo, never that its results moved since', () => {
    const [e1, ...others] = SIGNED_PGT_ANALYSIS.combined;
    const signedAs = (conclusion: typeof e1.conclusion) => ({
      pgt_analysis: { ...SIGNED_PGT_ANALYSIS, combined: [{ ...e1, conclusion }, ...others] },
    });
    const conclusion = pgtConclusion();
    expect(changes(signedAs(null), signedAs(conclusion)).sections).toBe('PGT embryo results (conclusions)');
    expect(changes(signedAs(conclusion), signedAs({ ...conclusion, note: 'Read again.' })).sections).toBe(
      'PGT embryo results (conclusions)',
    );
    expect(changes(signedAs(conclusion), signedAs({ ...conclusion, current: false })).sections).not.toContain('conclusions');
  });

  it('leaves out who found a package folder’s change and when', () => {
    const [change] = COMPLETE_SNAPSHOT.package_source_changes;
    const found = { ...change, detected_at: '2026-12-01T10:00:00+00:00', found_at_sign_out: true };
    expect(changes({}, { package_source_changes: [found] }).sections).toBe('');
    expect(changes({}, { package_source_changes: [{ ...found, kind: 'gone' }] }).sections).toBe(
      'package folders after their import',
    );
  });

  it('leaves out the release of the dosage file a conventional NIPT’s genes were looked up in', () => {
    const named = (genes: Partial<CniptFindingGenesOut>): Partial<ReportSnapshot> => {
      const finding = { ...segmentalLoss, genes: { ...segmentalLoss.genes!, ...genes } };
      return { cnipt: { ...CNIPT, samples: [{ ...CNIPT.samples[0], findings: [finding] }] } };
    };
    const newer = { dosage_releases: [{ release: '2026-12-22', checksum: 'sha-2' }] };
    expect(changes(named({}), named(newer)).sections).toBe('');
    expect(changes(named({}), named({ ...newer, dosage_sensitive: [] })).sections).toBe('conventional NIPT results');
  });

  it('leaves out the releases the evidence of a drifted CNV was read from, not what they say', () => {
    const drifted = (dosage: Partial<CnvDosageOut>): Partial<ReportSnapshot> => ({
      structural_drift: {
        checked: 1,
        drifted_count: 1,
        drifted: [structuralDriftEntry({ variant_id: 'sv-1', status: 'drifted', evidence_to: structuralEvidence({ dosage: cnvDosage(dosage) }) })],
      },
    });
    const newer = { dosage_releases: [{ release: '2026-12-22', checksum: 'sha-2' }], knowledgebase: null };
    expect(changes(drifted({}), drifted(newer)).sections).toBe('');
    expect(changes(drifted({}), drifted({ ...newer, genes_not_read: 3 })).sections).toBe('structural-variant evidence drift');
  });

  it('leaves out whether the family’s data changed after a search was marked, not the search', () => {
    const marked = (fields: Partial<SnapshotMarkedSearch>) => ({ marked_searches: { searches: [markedSearch(fields)] } });
    const before = marked({ variants_changed: false, pedigree_changed: false });
    expect(changes(before, marked({ variants_changed: true, pedigree_changed: true })).sections).toBe('');
    expect(changes(before, marked({ name: 'Another search' })).sections).toBe('marked searches');
  });

  it('leaves out how many other families have an SV of the couple', () => {
    const [gene] = COUPLE.at_risk;
    const [woman, man] = gene.partners;
    const withSv = (sv: Partial<CoupleFindingOut>): Partial<ReportSnapshot> => ({
      carrier_couple: {
        ...COUPLE,
        at_risk: [{ ...gene, partners: [{ ...woman, findings: [{ ...woman.findings[0], ...sv }] }, man] }],
      },
    });
    expect(changes(withSv({}), withSv({ other_families: 4 })).sections).toBe('');
    expect(changes(withSv({}), withSv({ weight: 'uncertain' })).sections).toBe('carrier couple');
  });

  it('leaves out what a newer ClinVar release says of the same variants, not the variants', () => {
    const checked = (release: string, fields: Partial<SnapshotKnownPathogenicVariant>): Partial<ReportSnapshot> => {
      const variant = knownPathogenic(fields);
      return {
        known_pathogenic: {
          ...(COMPLETE_SNAPSHOT.known_pathogenic as SnapshotKnownPathogenic),
          clinvar_release: release,
          variants: [variant],
        },
        unreviewed_findings: [
          { kind: 'small_variant', key: variant.variant_id, gene: null, reasons: ['clinvar_pathogenic'], status: null, samples: [], known_pathogenic: [variant], conclusion: null },
        ],
      };
    };
    const signed = checked('2026-12-14', {});
    expect(changes(signed, checked('2026-12-21', { clinvar: { classification: 'Pathogenic', stars: 3 } })).sections).toBe('');
    expect(changes(signed, checked('2026-12-14', { variant_id: '1-200-A-G' })).sections).toBe(
      'ClinVar pathogenic variants and findings whose review is not finished',
    );
  });
});

describe('the parts of a review', () => {
  // A key of the record in no part would change unsaid.
  it.each([
    ['a small variant’s', SMALL_VARIANT_PARTS, LIKELY, 'variant_id'],
    ['a structural variant’s', STRUCTURAL_VARIANT_PARTS, DELETION, 'variant_id'],
    ['a repeat’s or Paraphase region’s', FINDING_REVIEW_PARTS, HTT, 'key'],
  ])('cover every key of %s record', (_, parts, entry, id) => {
    expect([id, ...parts.flatMap(({ keys }) => [...keys] as string[])].sort()).toEqual(Object.keys(entry).sort());
  });
});
