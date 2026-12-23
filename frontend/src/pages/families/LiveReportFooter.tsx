import React from 'react';

import type { ApiAnnotationManifest } from '../../lib/apiTypes';
import type { ReportBuild } from '../../lib/appVersion';
import { analysisLabel } from '../../lib/familyAnalyses';
import { analysisManifest } from './AnnotationProvenanceSummary';
import ReportSoftwareIdentity from './ReportSoftwareIdentity';
import { describeModuleVersions } from './signedReferenceWording';

/** The live report's footer: when it was produced and by which build, and the annotation and
 * pipeline versions its data was built with. */
const LiveReportFooter: React.FC<{
  generatedAt: Date;
  reportBuild: ReportBuild;
  manifest: ApiAnnotationManifest | undefined;
  manifestFailed: boolean;
}> = ({ generatedAt, reportBuild, manifest, manifestFailed }) => {
  const analysisManifests = manifest?.analyses ?? [];
  return (
    <footer className="surface-card report-footer">
      <p className="report-footer-timestamp">
        Report generated {generatedAt.toISOString().replace('T', ' ').slice(0, 16)} UTC
      </p>
      <ReportSoftwareIdentity reportBuild={reportBuild} />
      {manifestFailed || analysisManifests.length <= 1 ? (
        <p className="report-footer-versions">
          <span className="report-footer-label">Modules &amp; versions:</span>{' '}
          {manifestFailed
            ? 'could not be loaded'
            : (describeModuleVersions(analysisManifest(manifest, null)?.modules ?? []) ??
              'not recorded for this family')}
        </p>
      ) : (
        // Each analysis's own versions: the page shows every analysis's data, each built with its
        // own, and a sign-out of one freezes that analysis's.
        analysisManifests.map((entry) => (
          <p key={entry.analysis_type ?? ''} className="report-footer-versions">
            <span className="report-footer-label">
              Modules &amp; versions ({analysisLabel(entry.analysis_type) ?? entry.analysis_type}):
            </span>{' '}
            {describeModuleVersions(entry.modules) ?? 'not recorded for this analysis'}
          </p>
        ))
      )}
    </footer>
  );
};

export default LiveReportFooter;
