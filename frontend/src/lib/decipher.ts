/**
 * The gene in DECIPHER's protein browser, the "DECIPHER" link in a variant card's link row: by
 * the gene, which names the same thing on every assembly, not by one assembly's coordinates.
 */
export const decipherGeneHref = (gene: string): string =>
  `https://www.deciphergenomics.org/gene/${encodeURIComponent(gene)}/overview/protein-genomic-info`;
