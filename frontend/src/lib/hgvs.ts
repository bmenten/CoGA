// VEP writes HGVSc and HGVSp on their accession (`ENST00000357654.9:c.68_69del`,
// `ENSP00000350283.3:p.Glu23ValfsTer17`). A variant card names the transcript once, above them,
// and shows the change alone; the ACMG evaluation reads an intronic position from it.
export const hgvsWithoutAccession = (value?: string | null): string | null => {
  const text = (value || '').trim();
  if (!text) return null;
  const match = /^[^\s:]+:([cgmnpr]\..*)$/.exec(text);
  return match ? match[1] : text;
};
