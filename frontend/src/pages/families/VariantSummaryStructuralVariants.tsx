import React from 'react';
import { useQuery } from '@tanstack/react-query';
import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import Histogram from '../../components/visualizations/Histogram';
import { compareChromosomes } from '../../lib/chromosomes';
import type {
  SharedStructuralVariantCountsOut,
  StructuralVariantSampleCountsOut,
  StructuralVariantSummaryOut,
} from '../../lib/apiSchema.generated';
import { VariantSummarySectionState } from './VariantSummarySectionState';

/**
 * The variant summary's structural variants: every SV caller's calls, HiFiCNV's copy-number
 * calls included. Per sample by type, per chromosome and type, shared between members, and
 * their sizes.
 */

// The size bins, in the order of the server's `length_bin` index.
const variantBinLabels = [
  '0',
  '1-10',
  '10-100',
  '100-1k',
  '1k-10k',
  '10k-100k',
  '100k-1M',
  '>1M',
];

const VariantSummaryStructuralVariants: React.FC<{ familyId: string }> = ({
  familyId,
}) => {
  const counts = useQuery<StructuralVariantSummaryOut>({
    queryKey: ['family', familyId, 'structural-variant-summary'],
    queryFn: async () => {
      const res = await api.get(
        apiPath`/families/${familyId}/structural-variant-summary`
      );
      return res.data as StructuralVariantSummaryOut;
    },
  });
  const shared = useQuery<SharedStructuralVariantCountsOut>({
    queryKey: ['family', familyId, 'shared-structural-variant-counts'],
    queryFn: async () => {
      const res = await api.get(
        apiPath`/families/${familyId}/shared-structural-variant-counts`
      );
      return res.data as SharedStructuralVariantCountsOut;
    },
  });
  const perSample = useQuery<StructuralVariantSampleCountsOut[]>({
    queryKey: ['family', familyId, 'structural-variant-sample-counts'],
    queryFn: async () => {
      const res = await api.get(
        apiPath`/families/${familyId}/structural-variant-sample-counts`
      );
      return res.data as StructuralVariantSampleCountsOut[];
    },
  });
  const [logScale, setLogScale] = React.useState(true);
  const data = counts.data;
  const sharedCounts = shared.data;
  const sampleCounts = perSample.data;

  // The server counts every SV by chromosome, type, caller and size bin; the tables and
  // histograms below are sums of those cells, made once per data load.
  const summary = React.useMemo(() => {
    const cells = data?.cells ?? [];
    const emptyBins = () => Array<number>(variantBinLabels.length).fill(0);
    const allBins = emptyBins();
    const byType: Record<string, number[]> = {};
    const bySource: Record<string, number[]> = {};
    const byChromType: Record<string, Record<string, number>> = {};
    const totalsByChrom: Record<string, number> = {};
    cells.forEach((cell) => {
      allBins[cell.length_bin] += cell.count;
      byType[cell.type] = byType[cell.type] ?? emptyBins();
      byType[cell.type][cell.length_bin] += cell.count;
      bySource[cell.source] = bySource[cell.source] ?? emptyBins();
      bySource[cell.source][cell.length_bin] += cell.count;
      byChromType[cell.chr] = byChromType[cell.chr] ?? {};
      byChromType[cell.chr][cell.type] =
        (byChromType[cell.chr][cell.type] ?? 0) + cell.count;
      totalsByChrom[cell.chr] = (totalsByChrom[cell.chr] ?? 0) + cell.count;
    });
    return {
      allBins,
      byType,
      bySource,
      byChromType,
      chromosomes: Object.keys(byChromType).sort(compareChromosomes),
      variantTypes: Object.keys(byType).sort(),
      totalsByChrom,
    };
  }, [data]);

  // The matrix has no totals. Each cell counts SVs per pair of carriers, so an SV
  // shared by three samples is in three cells: a row sum is not what that sample
  // carries, and the grand sum is not the number of SVs.
  const sampleNames = React.useMemo(
    () => Object.keys(sharedCounts ?? {}).sort(),
    [sharedCounts]
  );
  const sampleTypes = React.useMemo(
    () =>
      Array.from(
        new Set((sampleCounts ?? []).flatMap((row) => Object.keys(row.by_type)))
      ).sort(),
    [sampleCounts]
  );

  // Half a summary is not shown: the counts wait for every request of the section.
  const failed = counts.error ?? shared.error ?? perSample.error;
  if (!data || !sharedCounts || !sampleCounts || failed) {
    return (
      <section id="structural-variants" className="analysis-panel space-y-4">
        <h2 className="section-title">Structural variants</h2>
        <VariantSummarySectionState
          what="structural-variant summary"
          loading={counts.isLoading || shared.isLoading || perSample.isLoading}
          error={failed}
          onRetry={() => {
            if (counts.error) void counts.refetch();
            if (shared.error) void shared.refetch();
            if (perSample.error) void perSample.refetch();
          }}
        />
      </section>
    );
  }

  const {
    allBins,
    byType,
    bySource,
    byChromType,
    chromosomes,
    variantTypes,
    totalsByChrom,
  } = summary;

  return (
    <section id="structural-variants" className="analysis-panel space-y-4">
      <h2 className="section-title">Structural variants</h2>
      <p className="analysis-count">
        Total variants: {data.total}. From every SV caller, HiFiCNV’s
        copy-number calls included.
      </p>

      <h3 className="font-semibold">Per sample and type</h3>
      <div className="analysis-results-card overflow-x-auto">
        <table
          className="analysis-table table-sticky"
          aria-label="Structural variants per sample and type"
        >
          <thead>
            <tr>
              <th>Sample</th>
              {sampleTypes.map((type) => (
                <th key={type} className="text-center">
                  {type}
                </th>
              ))}
              <th className="text-center">Total</th>
            </tr>
          </thead>
          <tbody>
            {sampleCounts.map((row) => (
              <tr key={row.sample_id}>
                <td>{row.sample_id}</td>
                {sampleTypes.map((type) => (
                  <td key={type} className="text-center">
                    {row.by_type[type] ?? 0}
                  </td>
                ))}
                <td className="text-center">{row.total}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h3 className="font-semibold">Per chromosome and type</h3>
      <div className="analysis-results-card overflow-x-auto">
        <table
          className="analysis-table table-sticky"
          aria-label="Structural variants per chromosome and type"
        >
          <thead>
            <tr>
              <th>Chromosome</th>
              {variantTypes.map((type) => (
                <th key={type} className="text-center">
                  {type}
                </th>
              ))}
              <th className="text-center">Total</th>
            </tr>
          </thead>
          <tbody>
            {chromosomes.map((chr) => (
              <tr key={chr}>
                <td>{chr}</td>
                {variantTypes.map((type) => (
                  <td key={type} className="text-center">
                    {(byChromType[chr] && byChromType[chr][type]) || 0}
                  </td>
                ))}
                <td className="text-center">{totalsByChrom[chr]}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h3 className="font-semibold">Shared and unique variants</h3>
      <div className="analysis-results-card overflow-x-auto">
        <table
          className="analysis-table table-sticky"
          aria-label="Shared and unique structural variants"
        >
          <thead>
            <tr>
              <th>Sample</th>
              {sampleNames.map((name) => (
                <th key={name} className="text-center">
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {sampleNames.map((row) => (
              <tr key={row}>
                <td>{row}</td>
                {sampleNames.map((col) => (
                  <td key={col} className="text-center">
                    {sharedCounts[row][col] ?? 0}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="analysis-count">
        Diagonal counts denote variants unique to the individual; off-diagonal
        counts show variants the two samples share. A variant shared by three or
        more samples is counted in every pair, so the cells do not add up to a
        total.
      </p>

      {/* The scale of the length histograms below (all variants, by type, by caller), above them
          rather than in the page's header. */}
      <div className="analysis-graph-toolbar">
        <span className="stat-label">Length histograms</span>
        <button
          type="button"
          onClick={() => setLogScale((s) => !s)}
          className="button-ghost"
        >
          {logScale ? 'Linear scale' : 'Log scale'}
        </button>
      </div>

      <div className="viz-panel space-y-2">
        <h3 className="font-semibold">All lengths</h3>
        <Histogram
          subject="SV lengths"
          data={[]}
          counts={allBins}
          binLabels={variantBinLabels}
          logScale={logScale}
        />
      </div>

      <h3 className="font-semibold">Lengths by type</h3>
      <div className="variant-summary-grid">
        {Object.entries(byType).map(([type, typeBins]) => (
          <div
            key={type}
            className="viz-panel space-y-2"
            data-histogram-group="type"
          >
            <h4 className="font-semibold">{type}</h4>
            <Histogram
              subject={`${type} lengths`}
              data={[]}
              counts={typeBins}
              binLabels={variantBinLabels}
              logScale={logScale}
            />
          </div>
        ))}
      </div>

      <h3 className="font-semibold">Lengths by caller</h3>
      <div className="variant-summary-grid">
        {Object.entries(bySource).map(([source, sourceBins]) => (
          <div
            key={source}
            className="viz-panel space-y-2"
            data-histogram-group="caller"
          >
            <h4 className="font-semibold">{source}</h4>
            <Histogram
              subject={`SV lengths from ${source}`}
              data={[]}
              counts={sourceBins}
              binLabels={variantBinLabels}
              logScale={logScale}
            />
          </div>
        ))}
      </div>
    </section>
  );
};

export default VariantSummaryStructuralVariants;
