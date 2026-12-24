import React, { useMemo } from 'react';
import { useParams, useSearchParams, Link } from 'react-router';
import IgvViewer from '../../components/IgvViewer';
import { sortFamilyMembersProbandFirst } from '../../lib/familyMembers';
import { familyAnalysisTypes } from '../../lib/familyAnalyses';
import {
  formatResolvedReferenceLabel,
  mapAssemblyToIgvGenome,
  useFamilyReference,
} from '../../lib/reference';
import PageState from '../../components/PageState';
import FamilyLoadFailure from '../../components/FamilyLoadFailure';
import FamilyPageBanners from '../../components/FamilyPageBanners';
import { familyPagePath, raw, routePath } from '../../lib/routePath';
import { useFamilyRecord } from '../../lib/useFamilyRecord';

const FamilyIgvPage: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const [searchParams] = useSearchParams();
  const initialLocus = searchParams.get('locus') || undefined;
  const projectIdParam = searchParams.get('project_id') || undefined;
  const backSearch = searchParams.get('back') || undefined;
  // Only one of the app's family pages: the link chose it.
  const backPathParam = familyPagePath(searchParams.get('back_path')) ?? undefined;

  const { data, isLoading, isError, error, refetch } = useFamilyRecord(familyId);

  const {
    speciesName,
    assemblyName,
    assemblyValidated,
    isLoading: referenceLoading,
    isError: referenceFailed,
    retry: retryReference,
  } = useFamilyReference(
    data?.projects,
    projectIdParam,
  );
  const resolvedGenome = useMemo(() => mapAssemblyToIgvGenome(assemblyName), [assemblyName]);
  const referenceLabel = formatResolvedReferenceLabel(
    { speciesName, assemblyName, isError: referenceFailed },
    'Reference not linked',
  );

  if (!familyId) {
    return <p>Missing family identifier</p>;
  }

  if (isLoading || (data?.projects?.length && referenceLoading)) {
    return (
      <PageState
        loading
        kicker="Viewer"
        title="Loading IGV workspace"
        message="Resolving family context and genome reference before opening the viewer."
      />
    );
  }

  if (isError) {
    return (
      <FamilyLoadFailure
        kicker="Viewer"
        what="Family"
        error={error}
        notFoundMessage="The IGV view could not resolve the requested family."
        onRetry={() => void refetch()}
      />
    );
  }

  if (!data) {
    return (
      <PageState
        kicker="Viewer"
        title="Family not found"
        message="The IGV view could not resolve the requested family."
      />
    );
  }

  // The project catalogue failed: the reference is unknown, not missing.
  if (referenceFailed) {
    return (
      <PageState
        kicker="Viewer"
        title="Reference could not be loaded"
        message="The family's project, and with it the reference assembly, could not be loaded. IGV needs it to load the genome."
        action={
          <button type="button" className="button-secondary" onClick={retryReference}>
            Retry
          </button>
        }
      />
    );
  }

  if (!assemblyName) {
    return (
      <PageState
        kicker="Viewer"
        title="Reference not linked"
        message="This IGV workspace requires a project-linked assembly."
      />
    );
  }

  // Another assembly's genome would draw the reads and variants at the wrong positions: an
  // assembly the mapping does not know opens no genome.
  if (!resolvedGenome) {
    return (
      <PageState
        kicker="Viewer"
        title={`No IGV genome for ${assemblyName}`}
        message={`IGV shows the reads on the genome of the family's reference assembly, and CoGA knows no IGV genome for ${assemblyName}. It opens none rather than another assembly's, on which the reads and variants would be drawn at the wrong positions.`}
      />
    );
  }

  // A link may open one member's reads (an embryo's, at a causal variant): the others are a click away.
  const sampleParam = searchParams.get('sample');
  const members = sortFamilyMembersProbandFirst(data.members).map((m) => m.sample_id);
  const shown = members.filter((sampleId) => sampleId === sampleParam);
  const allMembers = new URLSearchParams(searchParams);
  allMembers.delete('sample');

  return (
    <div className="page-shell analysis-shell">
      <section className="surface-card page-top-card">
        <div className="page-header">
          <div className="space-y-2">
            <p className="page-kicker">Viewer</p>
            <h1 className="catalog-card-title">IGV for family {familyId}</h1>
            <p className="catalog-card-copy">
              {referenceLabel}
              {initialLocus ? ` • ${initialLocus}` : ''}
              {shown.length ? ` • the reads of ${shown[0]}` : ''}
            </p>
          </div>
          <div className="inline-actions">
            {shown.length ? (
              <Link to={`?${allMembers}`} className="button-secondary hover:no-underline">
                Show every member
              </Link>
            ) : null}
            <Link
              to={backPathParam || routePath`/families/${familyId}/small-variants${raw(backSearch ? `?${backSearch}` : '')}`}
              className="button-secondary hover:no-underline"
            >
              Back
            </Link>
          </div>
        </div>
        <FamilyPageBanners
          metadata={data.metadata}
          purpose={data.purpose}
          packageSourceChanges={data.package_source_changes}
          assemblyScope={{ name: assemblyName, validated: assemblyValidated }}
        />
      </section>
      <section className="viz-panel">
        <IgvViewer
          familyId={familyId}
          sampleIds={shown.length ? shown : members}
          genome={resolvedGenome}
          locus={initialLocus}
          severalAnalyses={familyAnalysisTypes(data.metadata).length > 1}
        />
      </section>
    </div>
  );
};

export default FamilyIgvPage;
