import React, { useEffect } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { MendeliomeVersionOut, NewGeneCandidatesOut } from '../../lib/apiSchema.generated';
import { hgvsWithoutAccession } from '../../lib/hgvs';
import QueryFailure from '../../components/QueryFailure';
import { SEGREGATION_MODE_LABELS } from '../families/smallVariantResultUtils';
import { CarriersCell, FamilyCell, GeneVariantsLink, SignedVersionCell } from './signedAnalysisCells';

const mendeliomeName = (mendeliome: MendeliomeVersionOut): string =>
  `Mendeliome version ${mendeliome.version}${mendeliome.monarch_release ? ` (Monarch ${mendeliome.monarch_release})` : ''}`;

/** How far the search is, or what it read once it is done. */
const searchedText = (mendeliome: MendeliomeVersionOut, analyses: number, next: number | null): string => {
  if (analyses === 0) {
    return `${mendeliomeName(mendeliome)} holds no gene that was not in it when the project’s analyses were signed.`;
  }
  return next === null
    ? `Searched every analysis signed before ${mendeliomeName(mendeliome)}: ${analyses}.`
    : `Searched ${next} of ${analyses} signed analyses…`;
};

/**
 * The variants of a project's signed rare-disease analyses in genes linked to a disease since
 * their sign-out that are rare and damaging, fit the gene's inheritance and nobody reviewed (the
 * owner's decisions of 2026-12-22). The server searches a batch of analyses at a time; the page
 * asks for the next one until it has them all. Read only, as the page.
 */
const NewGeneCandidates: React.FC<{ projectId: string }> = ({ projectId }) => {
  const list = useInfiniteQuery<NewGeneCandidatesOut>({
    queryKey: ['new-gene-candidates', projectId],
    initialPageParam: 0,
    queryFn: async ({ pageParam, signal }) =>
      (
        await api.get(apiPath`/projects/${projectId}/new-gene-candidates`, { params: { offset: pageParam }, signal })
      ).data as NewGeneCandidatesOut,
    getNextPageParam: (last) => last.next,
  });
  const { fetchNextPage, hasNextPage, isError, isFetching } = list;
  useEffect(() => {
    if (hasNextPage && !isFetching && !isError) void fetchNextPage();
  }, [fetchNextPage, hasNextPage, isError, isFetching]);

  const pages = list.data?.pages ?? [];
  const last = pages.at(-1);
  const items = pages.flatMap((page) => page.items);
  const svsNotRead = [...new Set(pages.flatMap((page) => page.svs_not_read))];
  const genes = new Map(pages.flatMap((page) => page.genes).map((gene) => [gene.symbol, gene]));
  return (
    <section className="surface-card space-y-3" aria-label="In genes linked to a disease since">
      <h3 className="report-subheading">In genes linked to a disease since</h3>
      <p className="report-paragraph">
        Variants in genes that CoGA’s Mendeliome, the genes Monarch links to a Mendelian disease, holds only since the
        analysis was signed. Listed are those that meet the cut-offs of the Phenotype priority preset, fit the gene’s
        known inheritance in the family as it is now (either, where none is known) and that nobody reviewed. Saving a
        class or a tag on a variant, Excluded for example, takes it off this list. NIPT and PGT analyses, and families
        without an affected member, are not searched.
      </p>
      {isError ? (
        <QueryFailure
          what="the variants in newly linked genes"
          error={list.error}
          onRetry={() => void (last ? fetchNextPage() : list.refetch())}
        />
      ) : null}
      {last ? (
        <p className="report-paragraph" role="status">
          {last.mendeliome
            ? searchedText(last.mendeliome, last.analyses, last.next)
            : 'CoGA holds no Mendeliome to compare with. It is built on the Panels page.'}
        </p>
      ) : isError ? null : (
        <p className="report-paragraph">Searching the project’s signed analyses…</p>
      )}
      {svsNotRead.length ? (
        <p className="status-note status-note--warning" role="note" aria-label="Structural variants not read">
          The structural variants of {svsNotRead.join(', ')} could not be read: a pair of a small variant with one is
          missing here.
        </p>
      ) : null}
      {items.length ? (
        <div className="data-table-shell">
          <table className="analysis-table" aria-label="Variants in genes linked to a disease since">
            <thead>
              <tr>
                <th>Family</th>
                <th>Signed version</th>
                <th>Gene</th>
                <th>Linked to</th>
                <th>Variant</th>
                <th>Fits</th>
                <th>Carried by</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const gene = genes.get(item.gene);
                return (
                  <tr key={`${item.family_id}-${item.analysis ?? ''}-${item.variant_id}-${item.gene}`}>
                    <FamilyCell item={item} />
                    <SignedVersionCell item={item} />
                    <td>
                      <GeneVariantsLink item={item} gene={item.gene} projectId={projectId} />
                    </td>
                    <td>
                      {gene?.diseases.map((disease) => (
                        <div key={disease}>{disease}</div>
                      ))}
                      <div>{gene?.inheritance.length ? gene.inheritance.join(', ') : 'Inheritance not curated'}</div>
                    </td>
                    <td>
                      {item.variant_id}
                      {[item.hgvsc, item.hgvsp].filter(Boolean).map((hgvs) => (
                        <div key={hgvs}>{hgvsWithoutAccession(hgvs)}</div>
                      ))}
                      {item.consequence ? <div>{item.consequence.replaceAll('_', ' ')}</div> : null}
                    </td>
                    <td>{item.inheritance.map((mode) => SEGREGATION_MODE_LABELS[mode]).join(', ')}</td>
                    <CarriersCell carriers={item.carriers} />
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : last?.analyses && last.next === null ? (
        <p className="report-paragraph">None of them holds such a variant.</p>
      ) : null}
    </section>
  );
};

export default NewGeneCandidates;
