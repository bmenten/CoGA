/** Whether a couple's context marks the two as related ("consanguineous", "related, first cousins") in
 * a clause that does not deny it ("unrelated", "no known consanguinity"). The PGT calls read the same
 * couples as related (`marks_related` in haplotype_pedigree.py). */
export const marksRelated = (context: unknown): boolean =>
  String(context ?? '')
    .split(/[,;.]/)
    .some(
      (clause) =>
        /(?<![\w-])(consanguin|related)/i.test(clause) && !/\b(no|non|not|none|denied|excluded)\b/i.test(clause),
    );
