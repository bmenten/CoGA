import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { Browser as IgvBrowser, CreateOpt as IgvCreateOpt } from 'igv';
import api, { isAbsoluteUrl, resolveApiUrl, sessionAccessToken } from '../lib/api';
import { apiPath, raw } from '../lib/apiPath';
import type { AlignmentManifestEntryOut, SignalTrackManifestEntryOut } from '../lib/apiSchema.generated';
import PageState from './PageState';
import QueryFailure from './QueryFailure';
import { getErrorMessage } from '../lib/errorMessage';
import { loadIgv } from '../lib/igvLoader';
import { alignmentTrackName } from '../lib/alignmentTracks';

type DestroyableIgvBrowser = IgvBrowser & {
  destroy?: () => void;
};

interface IgvViewerProps {
  familyId: string;
  sampleIds: string[];
  /** The IGV genome of the family's assembly (`mapAssemblyToIgvGenome`); never a default. */
  genome: string;
  locus?: string;
  /** The family holds several analyses: each alignment track names the analysis whose reads it holds. */
  severalAnalyses?: boolean;
}

const logCleanupError = (action: string, error: unknown) => {
  if (process.env.NODE_ENV !== 'production') {
    console.warn(`[IgvViewer] ${action}`, error);
  }
};

const isAbortLikeError = (error: unknown) => {
  const candidate = error as { name?: string; code?: string } | null;
  return (
    candidate?.name === 'AbortError' ||
    candidate?.name === 'CanceledError' ||
    candidate?.code === 'ERR_CANCELED'
  );
};

const IgvViewer: React.FC<IgvViewerProps> = ({ familyId, sampleIds, genome, locus, severalAnalyses = false }) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const browserRef = useRef<DestroyableIgvBrowser | null>(null);
  const createSeqRef = useRef(0);
  const controllersRef = useRef<AbortController[]>([]);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  // The signal-track manifest failed: the alignments load without the depth and MAF
  // tracks, and that is said rather than looking like a family without them.
  const [signalTracksFailed, setSignalTracksFailed] = useState(false);
  const [retrySeq, setRetrySeq] = useState(0);

  const sampleIdsKey = JSON.stringify(sampleIds);
  const stableSampleIds = useMemo<string[]>(() => JSON.parse(sampleIdsKey), [sampleIdsKey]);

  useEffect(() => {
    const abortActiveControllers = () => {
      if (!controllersRef.current.length) return;
      controllersRef.current.forEach((controller) => {
        try {
          controller.abort();
        } catch (error) {
          logCleanupError('Failed to abort request controller', error);
        }
      });
      controllersRef.current = [];
    };

    const destroyCurrentBrowser = () => {
      if (!browserRef.current) return;
      try {
        browserRef.current.destroy?.();
      } catch (error) {
        logCleanupError('Failed to destroy IGV browser instance', error);
      }
      browserRef.current = null;
    };

    const removeMountNode = (mount?: Element | null) => {
      if (!mount) return;
      const parent = containerRef.current;
      if (!parent) return;
      if (!parent.contains(mount)) return;
      try {
        parent.removeChild(mount);
      } catch (error) {
        logCleanupError('Failed to remove IGV mount node', error);
      }
    };

    const removeStaleMountNodes = (activeSeq: number | null = null) => {
      const parent = containerRef.current;
      if (!parent) return;
      try {
        const nodes = parent.querySelectorAll('[data-igv-seq]');
        nodes.forEach((node) => {
          const seqAttr = (node as HTMLElement).getAttribute('data-igv-seq');
          if (activeSeq === null || seqAttr !== String(activeSeq)) {
            removeMountNode(node);
          }
        });
      } catch (error) {
        logCleanupError('Failed to prune IGV mount nodes', error);
      }
    };

    const seq = ++createSeqRef.current;
    let disposed = false;
    setErrorMessage(null);
    setSignalTracksFailed(false);

    const createBrowser = async () => {
      if (!containerRef.current) return;
      if (disposed || seq !== createSeqRef.current) return;

      // Tear down any current instance
      destroyCurrentBrowser();

      const base = api.defaults.baseURL;
      // IGV asks for the session's token at each request it makes, as the API client does: a
      // token read once, when the browser is built, runs out while the viewer stays open
      // (Microsoft's within about an hour). Without a session it sends none.
      const auth = { oauthToken: async () => (await sessionAccessToken()) ?? '' };
      let mount: HTMLDivElement | null = null;

      // Reset and capture controllers for this run
      abortActiveControllers();

      const controller = new AbortController();
      controllersRef.current.push(controller);
      try {
        const manifestParams = new URLSearchParams();
        stableSampleIds.forEach((sampleId) => manifestParams.append('sample', sampleId));
        const manifestQuery = raw(manifestParams.toString() ? `?${manifestParams.toString()}` : '');
        // The family ID is one encoded segment: it may hold `/`, `?`, `#`, `%` or `..`.
        const manifestUrl = apiPath`/cram/${familyId}/manifest${manifestQuery}`;
        const signalUrl = apiPath`/signal-tracks/${familyId}/manifest${manifestQuery}`;
        // Signal tracks are optional: a family imported without a depth caller has
        // none (an empty manifest), and a failed manifest must not stop the alignments
        // from loading either — but it is said, not taken for "none".
        const [manifestResponse, signalResponse] = await Promise.all([
          api.get(manifestUrl, { signal: controller.signal }),
          api.get(signalUrl, { signal: controller.signal }).catch((error: unknown) => {
            // An aborted request belongs to a view that is gone, not to this one.
            if (!disposed && seq === createSeqRef.current && !isAbortLikeError(error)) {
              setSignalTracksFailed(true);
            }
            return { data: [] as SignalTrackManifestEntryOut[] };
          }),
        ]);
        // The manifests hand out backend-relative URLs, which need the API base and the
        // session's token. An absolute URL is fetched as given, and never gets the token.
        const alignments = manifestResponse.data as AlignmentManifestEntryOut[];
        const alignmentTracks = alignments.map((entry) => ({
          name: alignmentTrackName(entry, alignments, severalAnalyses),
          type: 'alignment',
          format: entry.format,
          url: resolveApiUrl(entry.url, base),
          indexURL: resolveApiUrl(entry.index_url, base),
          ...(isAbsoluteUrl(entry.url) ? {} : auth),
        }));
        // A CNV caller's signal file (read depth, minor allele fraction, copy number), with
        // fixed axis bounds where the quantity has them; null bounds mean autoscale.
        const signalTracks = (signalResponse.data as SignalTrackManifestEntryOut[]).map((entry) => ({
          name: entry.name,
          type: 'wig',
          format: entry.format,
          url: resolveApiUrl(entry.url, base),
          // Depth is unbounded and sample-specific, so it autoscales; MAF is 0–0.5
          // by construction and gets a fixed axis so its band structure stays put
          // instead of rescaling with whatever is in view.
          ...(entry.min !== null && entry.max !== null
            ? { autoscale: false, min: entry.min, max: entry.max }
            : { autoscale: true }),
          ...(isAbsoluteUrl(entry.url) ? {} : auth),
        }));
        // Signal first: they are short, and an alignment track is tall enough to
        // push anything below it out of view at the locus the user just opened.
        const tracks = [...signalTracks, ...alignmentTracks];
        type GenomeArg = string | Record<string, unknown>;
        const igv = await loadIgv();

        if (disposed || seq !== createSeqRef.current || !containerRef.current) {
          return;
        }

        // Prepare a dedicated mount node only when we are about to create the browser.
        mount = document.createElement('div');
        mount.setAttribute('data-igv-seq', String(seq));
        containerRef.current.appendChild(mount);
        const mountNode = mount;

        const createWithGenome = async (g: GenomeArg) => {
          const opts = {
            tracks,
            locus: locus,
          } as IgvCreateOpt & { reference?: unknown; genome?: string };
          if (typeof g === 'string') {
            opts.genome = g;
          } else {
            opts.reference = g;
          }
          return (await igv.createBrowser(mountNode, opts)) as IgvBrowser;
        };

        // The genome the page resolved, and no other: a default would draw the reads on
        // another assembly's genome.
        let created: DestroyableIgvBrowser;
        try {
          created = (await createWithGenome(genome)) as DestroyableIgvBrowser;
        } catch (error) {
          logCleanupError(`Failed to create IGV browser for genome ${genome}`, error);
          throw error;
        }

        // If a newer creation started or we were disposed, destroy and remove this one.
        if (seq !== createSeqRef.current || disposed) {
          try {
            created.destroy?.();
          } catch (error) {
            logCleanupError('Failed to dispose IGV browser after race', error);
          }
          removeMountNode(mount);
          return;
        }

        browserRef.current = created;

        // Ensure locus is applied even if IGV resets after track init.
        try {
          if (locus) {
            await created.search(locus);
          }
        } catch (error) {
          logCleanupError(`Failed to search locus ${locus}`, error);
        }

        // Remove any stale mount nodes from prior attempts.
        removeStaleMountNodes(seq);
      } catch (error) {
        removeMountNode(mount);
        if (disposed || seq !== createSeqRef.current || isAbortLikeError(error)) {
          return;
        }
        logCleanupError('Failed to initialize IGV browser', error);
        setErrorMessage(getErrorMessage(error, 'Unable to load the IGV viewer.'));
      } finally {
        controllersRef.current = controllersRef.current.filter(
          (activeController) => activeController !== controller,
        );
      }
    };

    const creationTimer = window.setTimeout(() => {
      void createBrowser();
    }, 0);

    return () => {
      disposed = true;
      window.clearTimeout(creationTimer);
      // Abort any in-flight probes
      abortActiveControllers();
      destroyCurrentBrowser();
      // Remove all mount nodes to ensure no lingering DOM
      removeStaleMountNodes();
    };
    // Rebuild the browser only when what it shows changes: sampleIds compared by content.
  }, [familyId, genome, locus, retrySeq, severalAnalyses, stableSampleIds]);

  return (
    <>
      {errorMessage ? (
        <PageState
          kicker="Viewer"
          title="Unable to load IGV"
          message={errorMessage}
          action={
            <button
              type="button"
              onClick={() => {
                setErrorMessage(null);
                setRetrySeq((current) => current + 1);
              }}
            >
              Try again
            </button>
          }
          narrow
        />
      ) : null}
      {signalTracksFailed && !errorMessage ? (
        <QueryFailure
          what="the depth and MAF tracks"
          onRetry={() => setRetrySeq((current) => current + 1)}
          consequence="The alignments are shown without them."
        />
      ) : null}
      <div
        ref={containerRef}
        className={errorMessage ? 'igv-shell hidden' : 'igv-shell'}
        aria-hidden={errorMessage ? 'true' : undefined}
      />
    </>
  );
};

export default IgvViewer;
