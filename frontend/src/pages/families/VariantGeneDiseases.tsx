import { Fragment, type ReactNode } from 'react';
import type {
  GeneAcmgSecondaryFindingOut,
  GeneDosageSensitivityOut,
  GeneInheritanceOut,
  GenePenetranceGeneOut,
} from '../../lib/apiSchema.generated';
import { penetranceSources } from '../../lib/genePenetrance';
import { summarizeGeneDiseases, type GeneDiseaseLinks, type GeneDiseaseSummaryBasis } from './geneDiseaseLinks';

// Where the names on a card's top line come from, on hover of each name: the line names the
// diseases alone, and "More annotations & detail" lists each source's.
const BASIS_LINK_TITLES: Record<GeneDiseaseSummaryBasis, string> = {
  causal: 'Open in Monarch (causal)',
  omim: 'Open in OMIM',
  associated: 'Open in Monarch (associated only, not causal)',
};

// The longest list the expanded detail shows per source; the Gene Explorer has the rest.
const DETAIL_LIST_LENGTH = 8;

interface GeneDiseaseState {
  symbol?: string | null;
  // The gene's links, once the page's lookup answered.
  links?: GeneDiseaseLinks;
  failed: boolean;
  onRetry: () => void;
}

/**
 * The diseases the card's gene is linked to, in one line under the card's heading.
 *
 * A failed lookup says so rather than leaving the line out, which would read as a gene with no
 * known disease.
 */
export const GeneDiseaseSummaryLine = ({
  symbol,
  links,
  failed,
  onRetry,
  onShowAll,
}: GeneDiseaseState & { onShowAll: () => void }) => {
  if (!symbol) return null;
  const summary = links ? summarizeGeneDiseases(links) : null;
  const linkTitle = summary?.basis ? BASIS_LINK_TITLES[summary.basis] : undefined;
  return (
    <div className="variant-card-diseases">
      <span className="variant-card-col-key">Disease</span>
      {summary === null ? (
        failed ? (
          <span className="variant-card-empty-note">
            The gene–disease links could not be loaded.{' '}
            <button type="button" className="button-link" onClick={onRetry}>
              Retry
            </button>
          </span>
        ) : (
          <span className="variant-card-empty-note">Loading…</span>
        )
      ) : summary.basis === null ? (
        <span className="variant-card-empty-note">No gene–disease link cached for {symbol}</span>
      ) : (
        <>
          <span className="variant-card-diseases-names">
            {summary.diseases.map((disease, index) => (
              <Fragment key={disease.label}>
                {index ? ' · ' : null}
                {disease.href ? (
                  <a
                    href={disease.href}
                    target="_blank"
                    rel="noreferrer"
                    className="variant-card-disease-link"
                    title={linkTitle}
                  >
                    {disease.label}
                  </a>
                ) : (
                  disease.label
                )}
              </Fragment>
            ))}
          </span>
          {summary.more ? (
            <button
              type="button"
              className="button-link"
              title="Every link is under More annotations & detail"
              onClick={onShowAll}
            >
              +{summary.more} more
            </button>
          ) : null}
        </>
      )}
    </div>
  );
};

// Which way a mode reads, for its colour: dominant, recessive, or neither said.
const INHERITANCE_TONES: Record<GeneInheritanceOut['mode'], 'dominant' | 'recessive' | 'other'> = {
  AD: 'dominant',
  XLD: 'dominant',
  AR: 'recessive',
  XLR: 'recessive',
  SD: 'other',
  XL: 'other',
  MT: 'other',
  YL: 'other',
};

// ClinGen's dosage scores in a word.
const DOSAGE_SCORE_WORDS: Record<number, string> = {
  3: 'sufficient',
  2: 'emerging',
  1: 'little',
  0: 'no evidence',
  30: 'AR phenotype',
  40: 'unlikely',
};

const dosageTone = (score: number | null) =>
  score === 3 ? 'critical' : score === 2 ? 'warning' : score === 40 ? 'success' : 'neutral';

// The HI or TS chip opens ClinGen's dosage curation of the gene, where ClinGen names its page.
const DosageChip = ({
  curation,
  score,
  text,
  reportUrl,
}: {
  curation: 'HI' | 'TS';
  score: number | null;
  text: string | null;
  reportUrl: string | null;
}) => {
  if (score === null && !text) return null;
  const word = score !== null ? DOSAGE_SCORE_WORDS[score] : text;
  const className = `variant-card-chip variant-card-chip--${dosageTone(score)}`;
  const title = `${curation === 'HI' ? 'Haploinsufficiency' : 'Triplosensitivity'}: ${text ?? `score ${score}`}`;
  const label = `${curation}${score !== null ? ` ${score}` : ''}${word ? ` · ${word}` : ''}`;
  return reportUrl ? (
    <a href={reportUrl} target="_blank" rel="noreferrer" className={className} title={title}>
      {label}
    </a>
  ) : (
    <span className={className} title={title}>
      {label}
    </span>
  );
};

/** ClinGen's dosage curation of a gene: the gene's ClinGen page, and its HI and TS chips. */
export const DosageCuration = ({ dosage }: { dosage: GeneDosageSensitivityOut }) => (
  <span className="variant-card-gene-fact">
    <a
      href={dosage.gene_url}
      target="_blank"
      rel="noreferrer"
      className="variant-card-col-key variant-card-gene-fact-link"
      title="Open the gene in ClinGen"
    >
      ClinGen
    </a>
    <DosageChip
      curation="HI"
      score={dosage.haploinsufficiency_score}
      text={dosage.haploinsufficiency}
      reportUrl={dosage.report_url}
    />
    <DosageChip
      curation="TS"
      score={dosage.triplosensitivity_score}
      text={dosage.triplosensitivity}
      reportUrl={dosage.report_url}
    />
  </span>
);

/**
 * The gene's place on the ACMG secondary-findings list: a chip for a listed gene, with the
 * list's phenotype, category, inheritance and variants to report on hover; a note when the list
 * could not be read, so no chip never stands for a list nobody read. A gene the list leaves
 * out, or that no gene reference sync read it for, shows nothing here; the gene page says which.
 */
export const AcmgSecondaryFinding = ({ entry }: { entry: GeneAcmgSecondaryFindingOut }) => {
  if (entry.status === 'unread') {
    return (
      <span className="variant-card-gene-fact">
        <span className="variant-card-empty-note">The ACMG SF list could not be read</span>
      </span>
    );
  }
  if (entry.status !== 'listed') return null;
  const listName = entry.version ? `ACMG SF v${entry.version}` : 'ACMG SF';
  const detail = [entry.phenotype, entry.category, entry.inheritance, entry.variants_to_report]
    .filter(Boolean)
    .join(' · ');
  const title = `On ${listName}${detail ? `: ${detail}` : ''}`;
  return (
    <span className="variant-card-gene-fact">
      {entry.source_url ? (
        <a
          href={entry.source_url}
          target="_blank"
          rel="noreferrer"
          title={title}
          className="variant-card-chip variant-card-chip--strong variant-card-chip--link"
        >
          {listName}
        </a>
      ) : (
        <span className="variant-card-chip variant-card-chip--strong" title={title}>
          {listName}
        </span>
      )}
    </span>
  );
};

const acmgSfShown = (entry: GeneAcmgSecondaryFindingOut) => entry.status === 'listed' || entry.status === 'unread';

/**
 * The gene's place on the current list of genes known for incomplete penetrance: a chip naming
 * the sources, with the HPO diseases and the PanelApp panels that name it on hover. A gene the
 * list does not name shows nothing: neither source is complete, so that is no sign of full
 * penetrance.
 */
const IncompletePenetrance = ({ entry }: { entry: GenePenetranceGeneOut }) => {
  const named = [
    ...entry.hpo_diseases.map((disease) => `HPO: ${disease.name} (${disease.id})`),
    ...entry.panelapp_panels.map((panel) => `PanelApp: ${panel.name} v${panel.version}`),
  ];
  return (
    <span className="variant-card-gene-fact">
      <span
        className="variant-card-chip variant-card-chip--warning"
        title={[`Known for incomplete penetrance (${penetranceSources(entry)})`, ...named].join('\n')}
      >
        Incomplete penetrance
      </span>
    </span>
  );
};

/** A gene's curated modes of inheritance, each in its colour with the curations that state it. */
export const InheritanceModes = ({ inheritance }: { inheritance: GeneInheritanceOut[] }) => (
  <>
    {inheritance.map((entry) => (
      <span
        key={entry.mode}
        className={`variant-card-moi variant-card-moi--${INHERITANCE_TONES[entry.mode]}`}
        title={`${entry.label}: ${entry.evidence.join(', ')}`}
      >
        {entry.label}
      </span>
    ))}
  </>
);

/**
 * The card's gene in a line under its diseases: the modes of inheritance its curated disease
 * relationships name (GenCC, ClinGen), ClinGen's dosage curation where there is one, its place on
 * the ACMG secondary-findings list, and whether it is known for incomplete penetrance
 * (`penetrance`, the variant's entry on the current gene penetrance list).
 *
 * "None curated" is said only for a gene with a disease link, where a missing mode is worth
 * knowing; a gene without any of these shows nothing. While the lookup loads or after it failed,
 * the disease line above says so. What the gene's curations mean for the variant itself
 * (`children`) closes the line, whether the lookup answered or not.
 */
export const GeneCurationLine = ({
  links,
  penetrance = null,
  children = null,
}: Pick<GeneDiseaseState, 'links'> & { penetrance?: GenePenetranceGeneOut | null; children?: ReactNode }) => {
  const hasDisease = links ? summarizeGeneDiseases(links).basis !== null : false;
  const inheritance = links?.inheritance ?? [];
  const dosage = links?.dosage ?? null;
  const acmgSf = links?.acmg_secondary_finding ?? null;
  if (!inheritance.length && !hasDisease && !dosage && !(acmgSf && acmgSfShown(acmgSf)) && !penetrance && !children)
    return null;
  return (
    <div className="variant-card-gene-curation">
      {inheritance.length || hasDisease ? (
        <span className="variant-card-gene-fact">
          <span className="variant-card-col-key">Inheritance</span>
          {inheritance.length ? (
            <InheritanceModes inheritance={inheritance} />
          ) : (
            <span className="variant-card-empty-note">None curated in GenCC or ClinGen</span>
          )}
        </span>
      ) : null}
      {dosage ? <DosageCuration dosage={dosage} /> : null}
      {acmgSf ? <AcmgSecondaryFinding entry={acmgSf} /> : null}
      {penetrance ? <IncompletePenetrance entry={penetrance} /> : null}
      {children}
    </div>
  );
};

/**
 * Every gene–disease link of the card's gene, for its expanded detail: Monarch's and OMIM's.
 */
export const VariantGeneDiseases = ({ symbol, links, failed, onRetry }: GeneDiseaseState) => {
  if (!symbol) {
    return <p className="variant-card-empty-note">No gene assigned to this variant.</p>;
  }
  if (!links) {
    if (failed) {
      return (
        <p className="variant-card-empty-note" role="alert">
          The gene–disease associations of {symbol} could not be loaded.{' '}
          <button type="button" className="button-link" onClick={onRetry}>
            Retry
          </button>
        </p>
      );
    }
    return <p className="variant-card-empty-note">Loading gene–disease associations…</p>;
  }
  const { monarch, omim } = links;
  if (!monarch.length && !omim.length) {
    return <p className="variant-card-empty-note">No gene–disease associations cached for {symbol}.</p>;
  }

  return (
    <div className="variant-card-disease-groups">
      {monarch.length ? (
        <div>
          <p className="variant-card-disease-heading">Monarch ({monarch.length})</p>
          <ul className="variant-card-disease-list">
            {monarch.slice(0, DETAIL_LIST_LENGTH).map((entry) => (
              <li key={entry.mondo_id}>
                <a href={entry.monarch_url} target="_blank" rel="noreferrer">
                  {entry.disease_label}
                </a>
                {/* Whether the gene causes the disease or is merely associated changes
                    how the association should be read, so it is stated. */}
                {entry.causal ? <span className="variant-card-chip variant-card-chip--strong">causal</span> : null}
                {entry.sources.length ? (
                  <span className="variant-card-disease-source">{entry.sources.join(', ')}</span>
                ) : null}
              </li>
            ))}
          </ul>
          {monarch.length > DETAIL_LIST_LENGTH ? (
            <p className="variant-card-empty-note">
              +{monarch.length - DETAIL_LIST_LENGTH} more in the Gene Explorer.
            </p>
          ) : null}
        </div>
      ) : null}
      {omim.length ? (
        <div>
          <p className="variant-card-disease-heading">OMIM ({omim.length})</p>
          <ul className="variant-card-disease-list">
            {omim.slice(0, DETAIL_LIST_LENGTH).map((entry) => (
              <li key={`${entry.omim_id ?? ''}|${entry.label}`}>
                {entry.href ? (
                  <a href={entry.href} target="_blank" rel="noreferrer">
                    {entry.label}
                  </a>
                ) : (
                  <span>{entry.label}</span>
                )}
                {entry.omim_id ? <span className="variant-card-disease-source">MIM {entry.omim_id}</span> : null}
              </li>
            ))}
          </ul>
          {omim.length > DETAIL_LIST_LENGTH ? (
            <p className="variant-card-empty-note">+{omim.length - DETAIL_LIST_LENGTH} more in the Gene Explorer.</p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
};
