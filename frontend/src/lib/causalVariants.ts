/**
 * An indication's causal variants and its members' carrier tests, worded once for the family page, the embryos'
 * results, the sign-out's confirmation and the signed record, and the form an administrator enters them in
 * (backend/app/schemas/causal_variants.py). No call reads a causal variant, and CoGA gives no genotype of an embryo
 * at one: `NO_GENOTYPE_NOTE` says so where the two stand together.
 */
import type { CarrierTest, CausalVariant, PgtIndicationOut } from './apiSchema.generated';
import { joinWithAnd } from './format';

/** The most causal variants an indication has (`MAX_CAUSAL_VARIANTS`). */
const MAX_CAUSAL_VARIANTS = 2;

export type CarriedBy = NonNullable<CausalVariant['carried_by']>;

export const CARRIED_BY_LABELS: Record<CarriedBy, string> = {
  father: 'The father',
  mother: 'The mother',
  both: 'Both parents',
};

export const NO_GENOTYPE_NOTE =
  'CoGA gives no genotype of an embryo at a causal variant: each call is read from the haplotypes.';

/** An indication's causal variants, and the numbers of those the server found outside its region of interest
 * (`causal_variants.variants_outside`): none for the question a signed analysis was asked, which gives no numbers. */
type StatedVariants = Pick<PgtIndicationOut, 'causal_variants'> &
  Partial<Pick<PgtIndicationOut, 'causal_variants_outside'>>;

/** "c.10G>A, 7:1,500 G>A, carried by the father", or its name in words where it has no single position. */
const describeCausalVariant = (
  { chr, pos, ref, alt, name, carried_by: carriedBy }: CausalVariant,
  outside: boolean,
): string =>
  [
    name,
    pos ? `${chr}:${pos.toLocaleString()} ${ref}>${alt}${outside ? ' (⚠ outside the region of interest)' : ''}` : null,
    carriedBy ? `carried by ${CARRIED_BY_LABELS[carriedBy].toLowerCase()}` : null,
  ]
    .filter(Boolean)
    .join(', ');

/** A line for each variant, numbered where there are two and with a warning where it lies outside the region, or one
 * that says none is recorded. */
export const causalVariantLines = ({
  causal_variants: variants,
  causal_variants_outside: outside = [],
}: StatedVariants): string[] => {
  const lines = variants.map(
    (variant, index) =>
      `${variants.length > 1 ? `${index + 1}. ` : ''}${describeCausalVariant(variant, outside.includes(index + 1))}`,
  );
  return lines.length ? lines : ['not recorded'];
};

/** "Causal variant: c.10G>A", "Causal variants: 1. c.10G>A; 2. a deletion of exon 2", "Causal variant: not recorded". */
export const describeCausalVariants = (stated: StatedVariants): string =>
  `Causal variant${stated.causal_variants.length > 1 ? 's' : ''}: ${causalVariantLines(stated).join('; ')}`;

/** The variants with a position, by their number, each with its span as the read viewer takes it (`chr` is held
 * without its prefix). */
export const placedVariants = (variants: CausalVariant[]): { number: number; locus: string }[] =>
  variants.flatMap(({ chr, pos, ref }, index) =>
    chr && pos && ref
      ? [{ number: index + 1, locus: `chr${chr}:${pos}-${pos + ref.length - 1}` }]
      : [],
  );

/** "causal variant 1, report R-1", or the report alone of a test that names no variant. */
export const describeCarrierTest = ({ variants = [], report }: CarrierTest): string =>
  [variants.length ? `causal variant ${joinWithAnd(variants.map(String))}` : null, `report ${report}`]
    .filter(Boolean)
    .join(', ');

/**
 * The carrier tests an indication's calls rest on, a line for each person: "MGF: causal variant 1, report R-1".
 * What a sign-out will ask for (`signout_indications.py`) is said to be not recorded.
 */
export const describeTestsRestedOn = ({
  carrier_tests_of: samples,
  members,
  causal_variants: variants,
}: Pick<PgtIndicationOut, 'carrier_tests_of' | 'causal_variants'> & {
  members: Pick<PgtIndicationOut['members'][number], 'sample' | 'carrier_test'>[];
}): { sample: string; recorded: boolean; text: string }[] =>
  samples.map((sample) => {
    const test = members.find((member) => member.sample === sample)?.carrier_test;
    if (!test) return { sample, recorded: false, text: 'not recorded' };
    const lacksVariant = variants.length > 0 && !test.variants?.length;
    return {
      sample,
      recorded: !lacksVariant,
      text: `${describeCarrierTest(test)}${lacksVariant ? ', causal variant not recorded' : ''}`,
    };
  });

/** A causal variant as the form holds it, each field as typed. */
export interface CausalVariantDraft {
  chr: string;
  pos: string;
  ref: string;
  alt: string;
  name: string;
  carriedBy: CarriedBy | '';
}

/** The form's rows: one for each variant an indication may have, blank where it has none. */
export const causalVariantDrafts = (variants: CausalVariant[]): CausalVariantDraft[] =>
  Array.from({ length: MAX_CAUSAL_VARIANTS }, (_, index) => {
    const { chr, pos, ref, alt, name, carried_by: carriedBy }: CausalVariant = variants[index] ?? {};
    return {
      chr: chr ?? '',
      pos: pos ? String(pos) : '',
      ref: ref ?? '',
      alt: alt ?? '',
      name: name ?? '',
      carriedBy: carriedBy ?? '',
    };
  });

const place = ({ chr, pos, ref, alt }: CausalVariantDraft): string[] =>
  [chr, pos.replaceAll(',', ''), ref, alt].map((value) => value.trim());

export const isBlankVariant = (draft: CausalVariantDraft): boolean =>
  !Object.values(draft).some((value) => value.trim());

/** What to do before a row can be saved, or null. The rest, such as another chromosome than the region's, the save says. */
export const causalVariantProblem = (draft: CausalVariantDraft): string | null => {
  if (isBlankVariant(draft)) return null;
  const given = place(draft);
  if (given.every((value) => !value)) return draft.name.trim() ? null : 'give its position and alleles, or name it in words';
  if (given.some((value) => !value)) return 'give the chromosome, position, reference and alternate allele together';
  return /^\d+$/.test(given[1]) ? null : 'give the position as a number';
};

/** The rows as a save gives them, blank ones left out, and the number each row then has. */
export const savedCausalVariants = (
  drafts: CausalVariantDraft[],
): { variants: CausalVariant[]; numberOf: Map<number, number> } => {
  const filled = drafts.flatMap((draft, index) => (isBlankVariant(draft) ? [] : [{ draft, row: index + 1 }]));
  return {
    variants: filled.map(({ draft }) => {
      const [chr, pos, ref, alt] = place(draft);
      return {
        chr: chr || null,
        pos: pos ? Number(pos) : null,
        ref: ref || null,
        alt: alt || null,
        name: draft.name.trim() || null,
        carried_by: draft.carriedBy || null,
      };
    }),
    numberOf: new Map(filled.map(({ row }, index) => [row, index + 1])),
  };
};
