import React from 'react';
import { Link } from 'react-router';
import { INHERITANCE_MODELS } from './familyIntakeDraft';

// The form that imports a pedigree already in PED format.
const PedUploadForm: React.FC<{
  importDisabled: boolean;
  loading: boolean;
  onSubmit: () => Promise<void>;
  pedInheritanceModel: string;
  pedObligateCarriers: string;
  pedProvenCarriers: string;
  pedRoiQuery: string;
  setPedFile: (file: File | null) => void;
  setPedInheritanceModel: (value: string) => void;
  setPedObligateCarriers: (value: string) => void;
  setPedProvenCarriers: (value: string) => void;
  setPedRoiQuery: (value: string) => void;
  userIsAdmin: boolean;
}> = ({
  importDisabled,
  loading,
  onSubmit,
  pedInheritanceModel,
  pedObligateCarriers,
  pedProvenCarriers,
  pedRoiQuery,
  setPedFile,
  setPedInheritanceModel,
  setPedObligateCarriers,
  setPedProvenCarriers,
  setPedRoiQuery,
  userIsAdmin,
}) => (
    <div className="surface-card-muted space-y-4">
      <div className="space-y-2">
        <p className="page-kicker">Existing file</p>
        <h3 className="section-title">Import pedigree</h3>
        <p className="text-sm leading-7 text-(--color-text-muted)">
          Use this when the pedigree structure already exists in PED format.
        </p>
      </div>
      <label className="field-label" htmlFor="dashboard-ped-file">
        PED file
        <input
          id="dashboard-ped-file"
          type="file"
          accept=".ped"
          onChange={(event) => setPedFile(event.target.files?.[0] || null)}
        />
      </label>
      <div className="grid gap-4 md:grid-cols-2">
        <label className="field-label" htmlFor="dashboard-ped-roi">
          ROI gene or region
          <input
            id="dashboard-ped-roi"
            value={pedRoiQuery}
            onChange={(event) => setPedRoiQuery(event.target.value)}
            placeholder="CFTR or chr7:117120000-117310000"
          />
        </label>
        <label className="field-label" htmlFor="dashboard-ped-inheritance">
          Inheritance model
          <select
            id="dashboard-ped-inheritance"
            value={pedInheritanceModel}
            onChange={(event) => setPedInheritanceModel(event.target.value)}
          >
            {INHERITANCE_MODELS.map((model) => (
              <option key={model || 'none'} value={model}>
                {model || 'Not specified'}
              </option>
            ))}
          </select>
        </label>
        <label className="field-label" htmlFor="dashboard-ped-obligate-carriers">
          Obligate carriers
          <input
            id="dashboard-ped-obligate-carriers"
            value={pedObligateCarriers}
            onChange={(event) => setPedObligateCarriers(event.target.value)}
            placeholder="Sample IDs, comma-separated"
          />
        </label>
        <label className="field-label" htmlFor="dashboard-ped-proven-carriers">
          Proven carriers
          <input
            id="dashboard-ped-proven-carriers"
            value={pedProvenCarriers}
            onChange={(event) => setPedProvenCarriers(event.target.value)}
            placeholder="Sample IDs, comma-separated"
          />
        </label>
      </div>
      <div className="action-row">
        <button
          type="button"
          disabled={importDisabled}
          onClick={onSubmit}
        >
          {loading ? 'Uploading...' : 'Import PED'}
        </button>
        {userIsAdmin ? (
          <Link to="/upload-data" className="subtle-link">
            Upload variant or BED data afterwards
          </Link>
        ) : null}
      </div>
    </div>
);

export default PedUploadForm;
