import { describe, expect, it } from 'vitest';

import {
  buildGnomadSvRegionHref,
  buildLiteraturePubmedHref,
  buildSmallVariantNavigation,
  buildReviewTagTooltip,
  buildSmallVariantExternalLinks,
  buildSvSecondHitHref,
  clinvarSearchTerm,
  describeFilterTranscript,
  formatGenomicChange,
  hgvsWithoutAccession,
  formatLocus,
  formatPredictionScore,
  formatReviewTagLabel,
  formatVariantTotal,
  getClinvarHighlightTone,
  getClinvarTone,
  getGnomadDataset,
  getReviewTagStyle,
  getUcscDb,
  isDeletedReviewTag,
  parseVariantIds,
  reviewClassChips,
  variantChangeForSearch,
  visibleReviewTagKeys,
} from '../smallVariantResultUtils';
import type {
  SmallVariant,
  SmallVariantTagDefinition,
  SvSecondHit,
} from '../smallVariantTypes';
import {
  ACMG_CLASSIFICATION_LABELS,
} from '../smallVariantTags';
import { tagDefinition } from '../../../test/tagDefinitions';
import { smallVariant, svSecondHit } from '../../../test/variants';
import reviewClassCases from './fixtures/review-class-cases.json';

const variant = (chr: string, start: number, ref: string, alt: string) =>
  ({ chr, start, ref, alt }) as Parameters<typeof formatGenomicChange>[0];

describe('hgvsWithoutAccession', () => {
  it('drops the accession VEP writes HGVSc and HGVSp on', () => {
    expect(hgvsWithoutAccession('ENST00000380152.8:c.7007G>A')).toBe('c.7007G>A');
    expect(hgvsWithoutAccession('ENSP00000369497.3:p.Arg2336His')).toBe('p.Arg2336His');
    expect(hgvsWithoutAccession('NM_000059.4:c.-26G>A')).toBe('c.-26G>A');
    expect(hgvsWithoutAccession('ENST00000456328.2:n.100A>G')).toBe('n.100A>G');
  });

  it('keeps a value without an accession as it is, and gives none for an empty one', () => {
    expect(hgvsWithoutAccession('c.7007G>A')).toBe('c.7007G>A');
    expect(hgvsWithoutAccession('something:else')).toBe('something:else');
    expect([hgvsWithoutAccession(''), hgvsWithoutAccession('  '), hgvsWithoutAccession(null)]).toEqual([null, null, null]);
  });
});

describe('formatGenomicChange', () => {
  it('writes a substitution at the variant position', () => {
    expect(formatGenomicChange(variant('13', 32316461, 'G', 'A'))).toBe('chr13:g.32316461G>A');
  });

  it('keeps a chr-prefixed chromosome as given', () => {
    expect(formatGenomicChange(variant('chrX', 100, 'C', 'T'))).toBe('chrX:g.100C>T');
  });

  it('drops the VCF padding base from a deletion and spans the deleted bases', () => {
    // ACT>A deletes CT at 101-102, not ACT at 100.
    expect(formatGenomicChange(variant('1', 100, 'ACT', 'A'))).toBe('chr1:g.101_102del');
    expect(formatGenomicChange(variant('1', 100, 'AC', 'A'))).toBe('chr1:g.101del');
  });

  it('places an insertion between the flanking bases', () => {
    expect(formatGenomicChange(variant('1', 100, 'A', 'ACT'))).toBe('chr1:g.100_101insCT');
  });

  it('writes a multi-base substitution as delins', () => {
    expect(formatGenomicChange(variant('1', 100, 'AC', 'TG'))).toBe('chr1:g.100_101delinsTG');
    expect(formatGenomicChange(variant('1', 100, 'ACT', 'AG'))).toBe('chr1:g.101_102delinsG');
  });

  it('trims a shared suffix before deciding the span', () => {
    // AAT>AT is a deletion of one A, not a two-base delins.
    expect(formatGenomicChange(variant('1', 100, 'AAT', 'AT'))).toBe('chr1:g.101del');
  });

  it('returns null for symbolic or absent alleles', () => {
    expect(formatGenomicChange(variant('1', 100, '<DEL>', 'A'))).toBeNull();
    expect(formatGenomicChange(variant('1', 100, '', 'A'))).toBeNull();
    expect(formatGenomicChange(variant('1', 100, 'A', 'A'))).toBeNull();
  });
});

describe('formatPredictionScore', () => {
  it('spaces the score off the call', () => {
    expect(formatPredictionScore('deleterious(0.01)')).toBe('deleterious (0.01)');
    expect(formatPredictionScore('tolerated(1)')).toBe('tolerated (1)');
  });

  it('un-snakes a multi-word call', () => {
    expect(formatPredictionScore('deleterious_low_confidence(0)')).toBe(
      'deleterious low confidence (0)',
    );
    expect(formatPredictionScore('probably_damaging(0.999)')).toBe('probably damaging (0.999)');
  });

  it('leaves a bare call alone apart from the underscores', () => {
    expect(formatPredictionScore('probably_damaging')).toBe('probably damaging');
  });

  it('renders a missing or no-call value as a dash', () => {
    expect(formatPredictionScore('')).toBe('—');
    expect(formatPredictionScore(null)).toBe('—');
    expect(formatPredictionScore('-')).toBe('—');
  });
});

describe('describeFilterTranscript', () => {
  // The card describes the variant's primary transcript; the annotation filters
  // held on another. The second transcript of the e2e ready case: SIFT tolerated on the
  // card's transcript, deleterious on the one the filter kept.
  const matched = {
    alt_allele: null,
    gene: 'SYN51',
    transcript_id: 'ENST_SYN51_2',
    impact: 'MODERATE',
    effect: 'missense_variant',
    hgvsc: 'ENST_SYN51_2:c.100C>T',
    hgvsp: null,
    lof: null,
    cadd_phred: 25.1,
    revel: 0.31,
    spliceai_max: null,
    sift: 'deleterious(0.02)',
    polyphen: 'probably_damaging(0.95)',
  };
  const card = {
    gene: 'SYN51',
    effect: 'missense_variant',
    lof: null,
    cadd_phred: 25.1,
    revel: 0.31,
    spliceai_max: null,
    sift: 'tolerated(0.2)',
    polyphen: 'benign(0.1)',
    filter_transcript: null,
  };

  it('names the transcript the filters held on, with the predictions that read otherwise', () => {
    expect(describeFilterTranscript({ ...card, filter_transcript: matched })).toEqual({
      transcriptId: 'ENST_SYN51_2',
      gene: null,
      details: ['SIFT deleterious (0.02)', 'PolyPhen probably damaging (0.95)'],
    });
  });

  it('says nothing when the filters held on the card’s own transcript', () => {
    expect(describeFilterTranscript({ ...card, filter_transcript: null })).toBeNull();
    expect(describeFilterTranscript(card)).toBeNull();
  });

  it('gives the consequence, LoF and scores that differ, and another gene', () => {
    expect(
      describeFilterTranscript({
        ...card,
        filter_transcript: {
          ...matched,
          gene: 'SYN51AS',
          effect: 'splice_donor_variant',
          impact: 'HIGH',
          lof: 'HC',
          revel: 0.714,
          spliceai_max: 0.91,
          sift: 'tolerated(0.2)',
          polyphen: null,
        },
      }),
    ).toEqual({
      transcriptId: 'ENST_SYN51_2',
      gene: 'SYN51AS',
      // CADD and SIFT read as the card's, the transcript has no PolyPhen.
      details: ['splice donor variant', 'LoF HC', 'REVEL 0.71', 'SpliceAI 0.91'],
    });
  });

  it('compares the values as the card writes them', () => {
    // A REVEL that rounds to the card's is not repeated.
    expect(
      describeFilterTranscript({
        ...card,
        filter_transcript: { ...matched, revel: 0.312, sift: 'tolerated(0.2)', polyphen: 'benign(0.1)' },
      })?.details,
    ).toEqual([]);
  });

  it("names another allele's transcript of a multi-allelic record", () => {
    expect(
      describeFilterTranscript({ ...card, alt_allele: 'T', filter_transcript: { ...matched, alt_allele: 'G' } })
        ?.details[0],
    ).toBe('ALT G');
  });

  it('copes with an annotation without a transcript ID', () => {
    expect(
      describeFilterTranscript({ ...card, filter_transcript: { ...matched, transcript_id: null } })
        ?.transcriptId,
    ).toBeNull();
  });
});

describe('parseVariantIds', () => {
  it('links a lone rsID to dbSNP', () => {
    expect(parseVariantIds('rs80359550')).toEqual([
      { id: 'rs80359550', source: 'dbSNP', href: 'https://www.ncbi.nlm.nih.gov/snp/rs80359550' },
    ]);
  });

  it('splits a comma-separated ID column and routes each to its own database', () => {
    expect(parseVariantIds('rs201819463,COSV53715949')).toEqual([
      {
        id: 'rs201819463',
        source: 'dbSNP',
        href: 'https://www.ncbi.nlm.nih.gov/snp/rs201819463',
      },
      {
        id: 'COSV53715949',
        source: 'COSMIC',
        href: 'https://cancer.sanger.ac.uk/cosmic/search?q=COSV53715949',
      },
    ]);
  });

  it('recognises an HGMD accession alongside an rsID', () => {
    const [, hgmd] = parseVariantIds('rs753078725,CM175273');
    expect(hgmd).toEqual({
      id: 'CM175273',
      source: 'HGMD',
      href: 'https://www.hgmd.cf.ac.uk/ac/mut.php?acc=CM175273',
    });
  });

  // VEP joins co-located ids with `&`, and the stored data uses it about as often as
  // the comma. Splitting only on commas left these whole and unlinked.
  it('splits an ampersand-joined pair', () => {
    expect(parseVariantIds('rs777972314&COSV106382136')).toEqual([
      {
        id: 'rs777972314',
        source: 'dbSNP',
        href: 'https://www.ncbi.nlm.nih.gov/snp/rs777972314',
      },
      {
        id: 'COSV106382136',
        source: 'COSMIC',
        href: 'https://cancer.sanger.ac.uk/cosmic/search?q=COSV106382136',
      },
    ]);
  });

  it('routes every HGMD class present in the data', () => {
    // CR/CM/CS/CD/CX/CP/CI/BM/HM/HD all occur in the stored ID column.
    for (const id of ['CR090490', 'CM950484', 'CS100321', 'CD0911544', 'CX1314995', 'CP015821', 'CI151835', 'BM1350102', 'HM972178', 'HD070030']) {
      const [entry] = parseVariantIds(`rs1&${id}`).slice(1);
      expect(entry.source, id).toBe('HGMD');
      expect(entry.href, id).toBe(`https://www.hgmd.cf.ac.uk/ac/mut.php?acc=${id}`);
    }
  });

  it('does not mistake a COSMIC accession for HGMD', () => {
    expect(parseVariantIds('COSV59694286')[0].source).toBe('COSMIC');
  });

  it('splits three ids joined by commas', () => {
    expect(parseVariantIds('rs477067,COSV61661500,COSV61661861').map((e) => e.id)).toEqual([
      'rs477067',
      'COSV61661500',
      'COSV61661861',
    ]);
  });

  it('keeps an unrecognised accession as unlinked text', () => {
    expect(parseVariantIds('rs1,WEIRD_ID_9')).toEqual([
      { id: 'rs1', source: 'dbSNP', href: 'https://www.ncbi.nlm.nih.gov/snp/rs1' },
      { id: 'WEIRD_ID_9', source: null, href: null },
    ]);
  });

  it('yields nothing for an empty or placeholder ID column', () => {
    expect(parseVariantIds('')).toEqual([]);
    expect(parseVariantIds(null)).toEqual([]);
    expect(parseVariantIds('.')).toEqual([]);
    expect(parseVariantIds(' , ')).toEqual([]);
  });

  it('drops repeats so the same accession is not linked twice', () => {
    expect(parseVariantIds('rs1;rs1 rs2').map((entry) => entry.id)).toEqual(['rs1', 'rs2']);
  });
});

describe('buildSvSecondHitHref', () => {
  const variant = (gene?: string, geneId?: string, hit?: Partial<SvSecondHit>) => ({
    gene: gene ?? null,
    gene_id: geneId ?? null,
    sv_second_hit: hit
      ? svSecondHit({
          sv_count: 1,
          sv_types: ['DEL'],
          has_deletion: true,
          phase: 'unknown',
          ...hit,
        })
      : null,
  });
  const locusHit = (chr: string, start: number, end: number, gene?: string) => ({
    chr,
    start,
    end,
    ...(gene ? { gene } : {}),
  });

  // The SVs' own span is not open to annotation-vs-coordinate disagreement, so it is
  // preferred over any gene filter.
  it('links to the span covering the SVs', () => {
    expect(
      buildSvSecondHitHref(variant('CR2', undefined, locusHit('1', 207494109, 207494110)), 'F1'),
    ).toBe('/families/F1/structural-variants?locus=1%3A207494109-207494110');
  });

  it('prefers the span even when a matched gene is present', () => {
    const href = buildSvSecondHitHref(
      variant('RPE', undefined, locusHit('10', 103251100, 103251101, 'UNC80')),
      'F1',
    );
    expect(href).toContain('locus=10%3A103251100-103251101');
    expect(href).not.toContain('gene=');
  });

  it('falls back to the gene list when the payload carries no span', () => {
    expect(buildSvSecondHitHref(variant('TRNT1'), 'F1')).toBe(
      '/families/F1/structural-variants?gene=TRNT1',
    );
  });

  it('carries the project through', () => {
    expect(
      buildSvSecondHitHref(variant('TRNT1', undefined, locusHit('3', 100, 200)), 'F1', 'P1'),
    ).toBe('/families/F1/structural-variants?locus=3%3A100-200&project_id=P1');
  });

  it('falls back to the gene id when there is no symbol', () => {
    expect(buildSvSecondHitHref(variant(undefined, 'ENSG00000072756'), 'F1')).toBe(
      '/families/F1/structural-variants?gene=ENSG00000072756',
    );
  });

  it('escapes a symbol that needs it', () => {
    expect(buildSvSecondHitHref(variant('HLA-DRB1'), 'F1')).toContain('gene=HLA-DRB1');
    expect(buildSvSecondHitHref(variant('C4A/C4B'), 'F1')).toContain('gene=C4A%2FC4B');
  });

  // A small variant can be annotated to several genes and the SV may sit on any of
  // them; filtering on the primary symbol then finds nothing.
  it('filters on the gene the SV actually hits, not the primary symbol', () => {
    expect(buildSvSecondHitHref(variant('RPE', undefined, { gene: 'UNC80' }), 'F1')).toBe(
      '/families/F1/structural-variants?gene=UNC80',
    );
  });

  it('falls back to the primary symbol when the payload names no gene', () => {
    expect(buildSvSecondHitHref(variant('TRNT1', undefined, undefined), 'F1')).toBe(
      '/families/F1/structural-variants?gene=TRNT1',
    );
  });

  it('declines without a gene or without a family', () => {
    expect(buildSvSecondHitHref(variant(), 'F1')).toBeNull();
    expect(buildSvSecondHitHref(variant('  '), 'F1')).toBeNull();
    expect(buildSvSecondHitHref(variant('TRNT1'), undefined)).toBeNull();
  });
});

describe('buildGnomadSvRegionHref', () => {
  const sv = (chr: string, start: number, end: number) =>
    ({ chr, start, end }) as Parameters<typeof buildGnomadSvRegionHref>[0]['variant'];

  it('opens the SV browser over the call span for GRCh38', () => {
    expect(
      buildGnomadSvRegionHref({
        variant: sv('2', 160120294, 160120688),
        speciesName: 'Homo sapiens',
        assemblyName: 'GRCh38',
      }),
    ).toBe(
      'https://gnomad.broadinstitute.org/region/2-160120294-160120688?dataset=gnomad_sv_r4',
    );
  });

  it('uses the v2 SV dataset for GRCh37', () => {
    const href = buildGnomadSvRegionHref({
      variant: sv('2', 100, 200),
      speciesName: 'Homo sapiens',
      assemblyName: 'GRCh37',
    });
    expect(href).toContain('dataset=gnomad_sv_r2_1');
  });

  it('strips a chr prefix, since gnomAD regions are unprefixed', () => {
    const href = buildGnomadSvRegionHref({
      variant: sv('chrX', 100, 200),
      speciesName: 'Homo sapiens',
      assemblyName: 'GRCh38',
    });
    expect(href).toContain('/region/X-100-200');
  });

  it('stays silent where gnomAD has nothing to compare against', () => {
    // T2T coordinates do not correspond to any gnomAD release.
    expect(
      buildGnomadSvRegionHref({
        variant: sv('1', 100, 200),
        speciesName: 'Homo sapiens',
        assemblyName: 'T2T-CHM13v2.0',
      }),
    ).toBeNull();
    expect(
      buildGnomadSvRegionHref({
        variant: sv('1', 100, 200),
        speciesName: 'Mus musculus',
        assemblyName: 'GRCm39',
      }),
    ).toBeNull();
  });

  it('never emits an inverted span', () => {
    const href = buildGnomadSvRegionHref({
      variant: sv('1', 500, 100),
      speciesName: 'Homo sapiens',
      assemblyName: 'GRCh38',
    });
    expect(href).toContain('/region/1-500-500');
  });
});

describe('getUcscDb', () => {
  it('links T2T-CHM13 to UCSC hs1 under each name the assembly carries', () => {
    for (const [name, version] of [
      ['T2T CHM13v2.0', 'T2T-CHM13v2.0'],
      ['T2T-CHM13v2.0', 'hs1'],
      ['T2T_CHM13v2.0', ''],
      ['hs1', 'hs1'],
    ]) {
      expect(getUcscDb('Homo sapiens', name, version)).toBe('hs1');
    }
  });

  it('links GRCh38 and GRCh37 as before, and another CHM13 release not to hs1', () => {
    expect(getUcscDb('Homo sapiens', 'GRCh38', 'p14')).toBe('hg38');
    expect(getUcscDb('Homo sapiens', 'GRCh37', 'p13')).toBe('hg19');
    // hs1 is T2T-CHM13v2.0: another release's genes lie elsewhere on the acrocentric arms.
    expect(getUcscDb('Homo sapiens', 'T2T-CHM13v1.0', 'v1.0')).toBeNull();
  });
});

// The UCSC and gnomAD links read GRCh38 and GRCh37 by a part of "name version": `hg38` anywhere
// in it gave GRCh38's links, ahead of the name. They now read the assembly as the backend does
// (`grc_build`, `is_t2t_chm13`): by its name, else by its version, each as a whole.
describe('getUcscDb and getGnomadDataset on GRCh38 and GRCh37', () => {
  const GRC_NAMES: [string, string, string, string][] = [
    ['GRCh38', 'p14', 'hg38', 'gnomad_r4'],
    ['hg38', 'hg38', 'hg38', 'gnomad_r4'],
    ['GRCh38.p14', '', 'hg38', 'gnomad_r4'],
    ['grch38', '', 'hg38', 'gnomad_r4'],
    ['GRCh37', 'p13', 'hg19', 'gnomad_r2_1'],
    ['hg19', 'hg19', 'hg19', 'gnomad_r2_1'],
    ['GRCh37.p13', '', 'hg19', 'gnomad_r2_1'],
    // A name no rule reads: the version decides.
    ['Homo_sapiens_assembly38', 'hg38', 'hg38', 'gnomad_r4'],
  ];

  it('links each name of GRCh38 and GRCh37 to its UCSC genome and gnomAD release', () => {
    for (const [name, version, ucscDb, gnomadDataset] of GRC_NAMES) {
      expect([getUcscDb('Homo sapiens', name, version), getGnomadDataset('Homo sapiens', name, version)]).toEqual([
        ucscDb,
        gnomadDataset,
      ]);
    }
  });

  it('lets the name decide over a version that holds another build', () => {
    // Never hg38 and gnomAD v4 for each, read from the version.
    expect(getUcscDb('Homo sapiens', 'GRCh37', 'hg38')).toBe('hg19');
    expect(getGnomadDataset('Homo sapiens', 'GRCh37', 'hg38')).toBe('gnomad_r2_1');
    expect(getUcscDb('Homo sapiens', 'T2T CHM13v2.0', 'GRCh38')).toBe('hs1');
    // gnomAD publishes no T2T release.
    expect(getGnomadDataset('Homo sapiens', 'T2T CHM13v2.0', 'GRCh38')).toBeNull();
    expect(
      buildGnomadSvRegionHref({
        variant: { chr: '1', start: 100, end: 200 } as Parameters<typeof buildGnomadSvRegionHref>[0]['variant'],
        speciesName: 'Homo sapiens',
        assemblyName: 'GRCh37',
        assemblyVersion: 'hg38',
      }),
    ).toContain('dataset=gnomad_sv_r2_1');
  });

  it('gives no GRCh38 or GRCh37 link for a name or version that merely holds one', () => {
    // As IGV opens no genome for them, and the backend reads no PARs: no guessed build.
    for (const [name, version] of [
      ['CHM13v1.1', 'hg38-liftover'],
      ['GRCh38_no_alt', ''],
      ['GRCh37-lite', ''],
    ]) {
      expect([getUcscDb('Homo sapiens', name, version), getGnomadDataset('Homo sapiens', name, version)]).toEqual([
        null,
        null,
      ]);
    }
  });
});

describe('formatVariantTotal', () => {
  it('shows an exact total as it is', () => {
    expect(formatVariantTotal(24680, false, 10000)).toBe('24,680');
    expect(formatVariantTotal(undefined)).toBe('0');
  });

  it('shows a count past its limit as the limit and a lower bound', () => {
    // The backend counts one past the limit to tell "more" from "exactly the limit".
    expect(formatVariantTotal(10001, true, 10000)).toBe('10,000+');
    // Without a limit it falls back to one less than the count sent.
    expect(formatVariantTotal(1001, true)).toBe('1,000+');
  });

  it('counts what a capped candidate read found, as a lower bound', () => {
    // 12 matches in a capped window: 12 or more, not "11+".
    expect(formatVariantTotal(12, true, 10000)).toBe('12+');
    // Nothing in a capped window is not "no matches".
    expect(formatVariantTotal(0, true, 10000)).toBe('0+');
  });
});

describe('visibleReviewTagKeys', () => {
  it('leaves out the review, excluded and report quick tags, which have their own toggles', () => {
    expect(
      visibleReviewTagKeys(['review', 'acmg_class_4', 'excluded', 'needs_sanger', 'report']),
    ).toEqual(['acmg_class_4', 'needs_sanger']);
  });

  it('keeps the order it is given, as the cards and tables sort it', () => {
    expect(visibleReviewTagKeys(['zeta', 'report', 'alpha'])).toEqual(['zeta', 'alpha']);
  });

  it('matches the quick tags by their exact key', () => {
    expect(visibleReviewTagKeys(['Review', 'reported', 'not_excluded'])).toEqual([
      'Review',
      'reported',
      'not_excluded',
    ]);
    expect(visibleReviewTagKeys([])).toEqual([]);
  });
});

// The owner's decision of 2026-11-10: the family page shows a small-variant review's class by
// one rule, in the table and on the cards alike. Over the shared cases, the chips show the class
// the rule gives, once, and no other class.
describe('reviewClassChips', () => {
  const classLabels = new Set(Object.values(ACMG_CLASSIFICATION_LABELS));
  // The classes a cell shows: the class tags among the chips, by their label, and the class chip.
  const classesShown = (chips: ReturnType<typeof reviewClassChips>) => [
    ...chips.tagKeys.map((key) => ACMG_CLASSIFICATION_LABELS[key]).filter((label) => classLabels.has(label)),
    ...(chips.chipLabel ? [chips.chipLabel] : []),
  ];

  it.each(reviewClassCases.cases)('shows the class the rule gives, once: $why', ({ classification, tags, shown }) => {
    const chips = reviewClassChips(classification, tags, tags);
    expect(chips.label).toBe(shown);
    expect(classesShown(chips)).toEqual(shown ? [shown] : []);
  });

  it('shows a class word beside the tag of another class as that word’s class alone', () => {
    const chips = reviewClassChips('VUS', ['acmg_class_4', 'needs_sanger'], ['acmg_class_4', 'needs_sanger']);
    expect(chips).toEqual({ label: 'VUS - class 3', tone: 'warning', tagKeys: ['needs_sanger'], chipLabel: 'VUS - class 3' });
  });

  it('shows the class tag’s chip, not the text, when the tag is the class shown', () => {
    const chips = reviewClassChips('VUS - class 3', ['acmg_class_4'], ['acmg_class_4']);
    expect(chips).toEqual({
      label: 'Likely pathogenic - class 4',
      tone: 'critical',
      tagKeys: ['acmg_class_4'],
      chipLabel: '',
    });
  });

  it('keeps a VUS tier and Secondary finding as tag chips, never taken for the class', () => {
    const tags = ['acmg_vus_hot', 'secondary_finding'];
    expect(reviewClassChips('My own words', tags, tags)).toMatchObject({
      label: 'My own words',
      tagKeys: tags,
      chipLabel: 'My own words',
    });
    expect(reviewClassChips(null, tags, tags)).toMatchObject({ label: '', tagKeys: tags, chipLabel: '' });
  });

  it('reads the class from every tag the review holds, the quick tags too, not only from the chips', () => {
    // The chips leave the quick tags out; the class is read from the review's own tags.
    expect(reviewClassChips(null, ['acmg_class_2', 'report'], ['acmg_class_2'])).toMatchObject({
      label: 'Likely benign - class 2',
      tagKeys: ['acmg_class_2'],
      chipLabel: '',
    });
  });
});

describe('review tag chips', () => {
  // A deleted custom tag stays on the reviews that hold it: its chip keeps the label and
  // colour, marked, so it is not taken for a tag that can still be added.
  const tag = (key: string, label: string, isActive?: boolean): SmallVariantTagDefinition =>
    tagDefinition({
      key,
      label,
      group: 'custom',
      color: '#336699',
      sort_order: 500,
      scope: 'global',
      is_custom: true,
      ...(isActive === undefined ? {} : { is_active: isActive }),
    });
  const tagMap = {
    needs_segregation: tag('needs_segregation', 'Needs segregation', true),
    probe_x: tag('probe_x', 'Probe X', false),
    review: tag('review', 'Review'),
  };

  it('reads a deleted tag by its label, marked', () => {
    expect(formatReviewTagLabel('probe_x', tagMap)).toBe('Probe X (deleted)');
    expect(isDeletedReviewTag('probe_x', tagMap)).toBe(true);
  });

  it('reads an active tag, or one listed without the flag, by its label alone', () => {
    expect(formatReviewTagLabel('needs_segregation', tagMap)).toBe('Needs segregation');
    expect(formatReviewTagLabel('review', tagMap)).toBe('Review');
    expect(isDeletedReviewTag('review', tagMap)).toBe(false);
  });

  it('reads a key the tag list does not hold as the bare key', () => {
    expect(formatReviewTagLabel('other_key', tagMap)).toBe('other_key');
    expect(isDeletedReviewTag('other_key', tagMap)).toBe(false);
  });

  it('dashes the border of a deleted tag only', () => {
    expect(getReviewTagStyle('probe_x', tagMap)).toHaveProperty('borderStyle', 'dashed');
    expect(getReviewTagStyle('needs_segregation', tagMap)).not.toHaveProperty('borderStyle');
    expect(getReviewTagStyle('other_key', tagMap)).not.toHaveProperty('borderStyle');
  });

  it('marks a deleted tag in its tooltip too', () => {
    expect(
      buildReviewTagTooltip({
        tagKey: 'probe_x',
        tagMap,
        tagMetadata: { probe_x: { updated_by: 'reviewer', updated_at: null } },
      }),
    ).toBe('Probe X (deleted) · reviewer');
  });
});

// The chip tone and the card's and table row's highlight read ClinVar's significance as the
// rest of the app does (clinvarClass): red for (likely) pathogenic alone, orange (warning) for
// a conflict that lists a (likely) pathogenic classification.
describe('ClinVar tones', () => {
  it.each([
    ['Pathogenic', 'critical', 'pathogenic'],
    ['Likely_pathogenic', 'critical', 'pathogenic'],
    ['Pathogenic/Likely_pathogenic', 'critical', 'pathogenic'],
    ['likely pathogenic, low penetrance', 'critical', 'pathogenic'],
    ['Pathogenic,_low_penetrance', 'critical', 'pathogenic'],
    ['Pathogenic|risk_factor', 'critical', 'pathogenic'],
    ['pathogenic&likely_pathogenic', 'critical', 'pathogenic'],
    ['uncertain_significance&likely_pathogenic', 'warning', 'warning'],
    ['benign&pathogenic', 'warning', 'warning'],
    ['benign&uncertain_significance', 'neutral', 'neutral'],
    ['benign&likely_benign', 'success', 'benign'],
    ['Conflicting_classifications_of_pathogenicity|risk_factor', 'warning', 'neutral'],
    ['risk_factor', 'warning', 'neutral'],
    ['Benign', 'success', 'benign'],
    ['Likely_benign', 'success', 'benign'],
    ['Benign/Likely_benign', 'success', 'benign'],
    ['Uncertain_significance', 'neutral', 'neutral'],
    ['Conflicting_classifications_of_pathogenicity', 'neutral', 'neutral'],
    [undefined, 'neutral', 'neutral'],
  ])('reads %s as a %s chip and a %s row', (clinvar, tone, highlight) => {
    expect(getClinvarTone(clinvar)).toBe(tone);
    expect(getClinvarHighlightTone(clinvar)).toBe(highlight);
  });
});

// A variant stored on "MT" is named chrM: prefixing it gave "chrMT", which neither the viewers
// nor IGV's genomes know, so IGV opened nowhere. Other names keep their spelling.
describe('the mitochondrion in a small variant locus', () => {
  it('names chrM, however the data spells it', () => {
    for (const chr of ['MT', 'M', 'chrM', 'chrMT']) {
      const variant = smallVariant({ id: `${chr}-3243`, chr, start: 3243, end: 3243, type: 'SNV' });
      expect(formatLocus(variant)).toBe('chrM:3,243-3,243');
      const { locus, igvHref } = buildSmallVariantNavigation({ variant, familyId: 'F1', locationSearch: '' });
      expect(locus).toBe('chrM:3243-3243');
      expect(igvHref).toContain('locus=chrM%3A3243-3243');
    }
  });
});

describe('the way back from IGV and the chromosome view', () => {
  const variant = smallVariant({ id: 'v', chr: '7', start: 100, end: 100, type: 'SNV' });

  it('leads to the family small-variant page unless the list is the NIPT page’s', () => {
    const family = buildSmallVariantNavigation({ variant, familyId: 'F1', locationSearch: '?gene=BRCA1', projectId: 'p1' });
    expect(family.igvHref).toContain(`back_path=${encodeURIComponent('/families/F1/small-variants?gene=BRCA1')}`);
    expect(family.viewHref).toBe('/families/F1/chromosome/7?gene=BRCA1&start=0&end=1000100&origin=small-variants&project_id=p1');

    const nipt = buildSmallVariantNavigation({ variant, familyId: 'F1', locationSearch: '?gene=BRCA1', listPage: 'nipt' });
    expect(nipt.igvHref).toContain(`back_path=${encodeURIComponent('/families/F1/nipt?gene=BRCA1')}`);
    expect(nipt.viewHref).toBe('/families/F1/chromosome/7?gene=BRCA1&start=0&end=1000100&origin=nipt');
  });

  it('keeps every other name as written', () => {
    expect(formatLocus(smallVariant({ id: '7-100', chr: '7', start: 100, end: 101, type: 'SNV' }))).toBe('chr7:100-101');
    expect(formatLocus(smallVariant({ id: 'un-5', chr: 'chrUn_KI270742v1', start: 5, end: 5, type: 'SNV' }))).toBe('chrUn_KI270742v1:5-5');
  });
});

// The literature link on a variant card: a PubMed search anchored on the gene (OR its protein
// change), AND the patient's HPO terms as an OR group of quoted phrases, each term once.
describe('buildLiteraturePubmedHref', () => {
  const searchTerm = (href: string | null): string | null => {
    if (href === null) return null;
    const url = new URL(href);
    expect(`${url.origin}${url.pathname}`).toBe('https://pubmed.ncbi.nlm.nih.gov/');
    return url.searchParams.get('term');
  };

  it('returns null without a gene', () => {
    expect(buildLiteraturePubmedHref({ gene: '' })).toBeNull();
    expect(buildLiteraturePubmedHref({ gene: '  ', proteinChange: 'p.Arg100Ter', hpoLabels: ['Seizure'] })).toBeNull();
  });

  it('searches the gene alone when there is nothing else', () => {
    expect(searchTerm(buildLiteraturePubmedHref({ gene: ' SCN1A ', proteinChange: ' ', hpoLabels: [' '] }))).toBe('SCN1A');
  });

  it('anchors on the gene and ORs the protein change', () => {
    expect(searchTerm(buildLiteraturePubmedHref({ gene: 'SCN1A', proteinChange: 'p.Arg100Ter' }))).toBe(
      '(SCN1A OR p.Arg100Ter)',
    );
  });

  it('ANDs an OR group of quoted HPO phenotype terms', () => {
    const href = buildLiteraturePubmedHref({
      gene: 'SCN1A',
      hpoLabels: ['Seizure', 'Intellectual disability', 'Seizure'],
    });
    expect(searchTerm(href)).toBe('SCN1A AND ("Seizure" OR "Intellectual disability")');
  });
});

// The card's ClinVar link where the annotation matched no ClinVar record. ClinVar knows no
// Ensembl accession, so the search is by the rsID, the MANE RefSeq transcript, the position or
// the gene — never by an Ensembl transcript's c. change.
describe('clinvarSearchTerm', () => {
  const brca1 = smallVariant({
    id: 'brca1-var',
    type: 'INDEL',
    chr: 'chr17',
    start: 43124027,
    end: 43124029,
    ref: 'ACT',
    alt: 'A',
    gene: 'BRCA1',
    gene_id: 'ENSG00000012048',
    hgvsc: 'ENST00000357654.9:c.68_69del',
  });

  it('searches the rsIDs first, also where a RefSeq HGVSc is known', () => {
    // ClinVar may name an indel in a repeat otherwise than VEP's HGVSc: the rsID finds the
    // records either way.
    expect(
      clinvarSearchTerm({
        variant: { ...brca1, mane_refseq_id: 'NM_007294.4', rsid: 'rs80357914' },
        assemblyName: 'GRCh38',
      }),
    ).toBe('rs80357914');
    expect(
      clinvarSearchTerm({
        variant: { ...brca1, hgvsc: 'NM_001407571.1:c.-123_-122del', rsid: 'rs80357914' },
        assemblyName: 'GRCh38',
      }),
    ).toBe('rs80357914');
  });

  it('searches the c. change on the MANE RefSeq transcript without an rsID, not the Ensembl one', () => {
    expect(clinvarSearchTerm({ variant: { ...brca1, mane_refseq_id: 'NM_007294.4' }, assemblyName: 'GRCh38' })).toBe(
      'NM_007294.4:c.68_69del',
    );
  });

  it('searches the HGVSc of a RefSeq transcript as it stands without an rsID', () => {
    expect(
      clinvarSearchTerm({ variant: { ...brca1, hgvsc: 'NM_001407571.1:c.-123_-122del' }, assemblyName: 'GRCh38' }),
    ).toBe('NM_001407571.1:c.-123_-122del');
  });

  it('searches the rsIDs alone, other identifiers left out', () => {
    expect(
      clinvarSearchTerm({ variant: { ...brca1, rsid: 'rs80357914&CM940165&COSV58787000' }, assemblyName: 'GRCh38' }),
    ).toBe('rs80357914');
    expect(clinvarSearchTerm({ variant: { ...brca1, rsid: 'rs1;rs2;rs1' }, assemblyName: 'GRCh38' })).toBe(
      'rs1 OR rs2',
    );
  });

  it("searches REF's span on the assembly without an rsID", () => {
    expect(clinvarSearchTerm({ variant: brca1, assemblyName: 'GRCh38' })).toBe(
      '17[chr] AND 43124027:43124029[chrpos38]',
    );
    expect(
      clinvarSearchTerm({ variant: { ...brca1, start: 41276044, end: 41276044 }, assemblyName: 'GRCh37' }),
    ).toBe('17[chr] AND 41276044[chrpos37]');
    expect(clinvarSearchTerm({ variant: { ...brca1, chr: 'chrM', start: 3243, end: 3243 }, assemblyName: 'GRCh38' })).toBe(
      'MT[chr] AND 3243[chrpos38]',
    );
  });

  it('searches the gene where ClinVar places no variant on the assembly', () => {
    expect(clinvarSearchTerm({ variant: brca1, assemblyName: 'T2T-CHM13' })).toBe('BRCA1[gene]');
    expect(clinvarSearchTerm({ variant: { ...brca1, gene: null, gene_id: null } })).toBe(
      'chr17:43,124,027-43,124,029',
    );
  });

  it('builds the link from the record, else from the search', () => {
    const clinvarHref = (fields: Partial<Parameters<typeof buildSmallVariantExternalLinks>[0]['variant']>) =>
      buildSmallVariantExternalLinks({ variant: { ...brca1, ...fields }, assemblyName: 'GRCh38' }).find(
        (link) => link.label === 'ClinVar',
      )?.href;
    expect(clinvarHref({ clinvar_variation_id: '17662', mane_refseq_id: 'NM_007294.4' })).toBe(
      'https://www.ncbi.nlm.nih.gov/clinvar/variation/17662/',
    );
    expect(clinvarHref({ mane_refseq_id: 'NM_007294.4' })).toBe(
      'https://www.ncbi.nlm.nih.gov/clinvar/?term=NM_007294.4%3Ac.68_69del',
    );
  });

  // The page of the gene's constraint (pLI, missense Z) the card's In silico column links to.
  it("opens the gene in gnomAD by its Ensembl ID, else its symbol, on an assembly gnomAD publishes", () => {
    const gnomadGeneHref = (fields: Partial<Parameters<typeof buildSmallVariantExternalLinks>[0]['variant']>, assemblyName = 'GRCh38') =>
      buildSmallVariantExternalLinks({ variant: { ...brca1, ...fields }, assemblyName }).find(
        (link) => link.label === 'gnomAD gene',
      )?.href;
    expect(gnomadGeneHref({ gene_id: 'ENSG00000012048.23' })).toBe(
      'https://gnomad.broadinstitute.org/gene/ENSG00000012048?dataset=gnomad_r4',
    );
    expect(gnomadGeneHref({ gene_id: null }, 'GRCh37')).toBe(
      'https://gnomad.broadinstitute.org/gene/BRCA1?dataset=gnomad_r2_1',
    );
    expect(gnomadGeneHref({ gene_id: 'ENSG00000012048' }, 'T2T-CHM13')).toBeUndefined();
  });
});

// The PubMed searches (the card's and the ACMG dialog's) name the change without the accession
// VEP writes it on: PubMed knows no Ensembl accession.
describe('the change a literature search names', () => {
  it('drops the accession', () => {
    expect(
      variantChangeForSearch({ hgvsp: 'ENSP00000350283.3:p.Glu23ValfsTer17', hgvsc: 'ENST00000357654.9:c.68_69del' }),
    ).toBe('p.Glu23ValfsTer17');
    expect(variantChangeForSearch({ hgvsp: 'ENSP00000350283.3:p.Ser10=', hgvsc: null })).toBe('p.Ser10=');
    expect(variantChangeForSearch({ hgvsp: null, hgvsc: 'ENST00000357654.9:c.81-5T>C' })).toBe('c.81-5T>C');
    expect(variantChangeForSearch({ hgvsp: null, hgvsc: null })).toBeNull();
  });

  it("searches the card's PubMed link on the gene and the change, else the rsID", () => {
    const pubmedTerm = (fields: Partial<SmallVariant>) => {
      const href = buildSmallVariantExternalLinks({
        variant: smallVariant({ id: 'v', type: 'SNV', chr: '17', start: 1, end: 1, gene: 'BRCA1', ...fields }),
      }).find((link) => link.label === 'PubMed')?.href;
      return href ? new URL(href).searchParams.get('term') : null;
    };
    expect(
      pubmedTerm({ hgvsp: 'ENSP00000350283.3:p.Glu23ValfsTer17', hgvsc: 'ENST00000357654.9:c.68_69del' }),
    ).toBe('BRCA1 p.Glu23ValfsTer17');
    expect(pubmedTerm({ rsid: 'rs80357914&COSV58787000' })).toBe('BRCA1 rs80357914');
  });
});
