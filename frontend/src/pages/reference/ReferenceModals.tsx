import React from 'react';
import AdminModal from '../../components/AdminModal';
import { datasetCopy } from './referenceCatalogConfig';
import type {
  AssemblyOut,
  AssemblyReferenceStatusOut,
  ReferenceImportSourceAssemblyOut,
  ReferenceImportSourceOrganismOut,
  SpeciesOut,
} from '../../lib/apiSchema.generated';

type SetState<T> = React.Dispatch<React.SetStateAction<T>>;

export type ReferenceModal = 'add' | 'manual' | 'upload';
export type SpeciesForm = { name: string; common_name: string; tax_id: string };
export type AssemblyForm = { species_id: string; assembly_name: string; version: string; release_date: string };
export type ReferenceUploadForm = { assembly_id: string; dataset_type: string };
export type AutoImportForm = { tax_id: string; ucsc_genome: string; overwrite: boolean };

export const AddReferenceModal: React.FC<{
  autoImportError: string | null;
  autoImportForm: AutoImportForm;
  autoImportSuccess: string | null;
  existingSourceAssembly: AssemblyOut | null;
  handleReferenceImport: (e: React.FormEvent) => Promise<void>;
  importing: boolean;
  selectedSourceAssembly: ReferenceImportSourceAssemblyOut | null;
  setActiveModal: SetState<ReferenceModal | null>;
  setAutoImportForm: SetState<AutoImportForm>;
  sourceAssemblies: ReferenceImportSourceAssemblyOut[];
  sourceOrganisms: ReferenceImportSourceOrganismOut[];
}> = ({
  autoImportError,
  autoImportForm,
  autoImportSuccess,
  existingSourceAssembly,
  handleReferenceImport,
  importing,
  selectedSourceAssembly,
  setActiveModal,
  setAutoImportForm,
  sourceAssemblies,
  sourceOrganisms,
}) => (
  <AdminModal
    title="Add organism / assembly (from UCSC)"
    onClose={() => {
      if (!importing) {
        setActiveModal(null);
      }
    }}
  >
    {autoImportError && (
      <p className="section-copy" style={{ color: 'var(--color-signature-red-dark)' }}>
        {autoImportError}
      </p>
    )}
    {autoImportSuccess && (
      <p className="section-copy" style={{ color: 'var(--color-secondary)' }}>
        {autoImportSuccess}
      </p>
    )}
    <form onSubmit={handleReferenceImport} className="field-grid">
      <label className="field-label">
        Source organism
        <select
          value={autoImportForm.tax_id}
          onChange={(e) =>
            setAutoImportForm({
              tax_id: e.target.value,
              ucsc_genome: '',
              overwrite: autoImportForm.overwrite,
            })
          }
          disabled={importing}
        >
          <option value="">Select organism</option>
          {sourceOrganisms.map((entry) => (
            <option key={entry.tax_id} value={entry.tax_id}>
              {entry.scientific_name}
              {entry.common_name ? ` (${entry.common_name})` : ''} • {entry.assembly_count} assemblies
            </option>
          ))}
        </select>
      </label>
      <label className="field-label">
        Source assembly
        <select
          value={autoImportForm.ucsc_genome}
          onChange={(e) =>
            setAutoImportForm((current) => ({
              ...current,
              ucsc_genome: e.target.value,
            }))
          }
          disabled={!autoImportForm.tax_id || importing}
        >
          <option value="">Select assembly</option>
          {sourceAssemblies.map((entry) => (
            <option key={entry.ucsc_genome} value={entry.ucsc_genome}>
              {entry.assembly_name} {entry.assembly_version} ({entry.ucsc_genome})
            </option>
          ))}
        </select>
      </label>
      <label className="field-label">
        Replace existing cytobands and genes
        <input
          type="checkbox"
          checked={autoImportForm.overwrite}
          onChange={(e) =>
            setAutoImportForm((current) => ({
              ...current,
              overwrite: e.target.checked,
            }))
          }
          disabled={importing}
        />
      </label>
      <button
        type="submit"
        className="form-button"
        disabled={importing || !autoImportForm.ucsc_genome}
      >
        {importing ? 'Downloading from UCSC…' : 'Download cytobands and genes'}
      </button>
      {importing && (
        <div className="reference-import-progress" aria-live="polite">
          <div className="reference-import-progress-shell">
            <div className="reference-import-progress-bar" />
          </div>
          <p className="dashboard-link-note">
            Fetching cytobands and gene tables from UCSC — this can take up to a minute.
          </p>
        </div>
      )}
    </form>
    {selectedSourceAssembly && (
      <div className="dashboard-link-stack">
        <p className="dashboard-link-note">
          <strong>{selectedSourceAssembly.assembly_name}</strong> will be stored locally as
          version <strong>{selectedSourceAssembly.assembly_version}</strong> and mapped to
          UCSC assembly <strong>{selectedSourceAssembly.ucsc_genome}</strong>.
        </p>
        {existingSourceAssembly && (
          <p className="dashboard-link-note">
            <strong>{existingSourceAssembly.assembly_name}</strong> already exists (version{' '}
            {existingSourceAssembly.version}). The import updates that assembly in place, with the
            version and release date UCSC states, and never adds a second one. Without{' '}
            <em>Replace existing cytobands and genes</em> it is refused while the assembly holds them.
          </p>
        )}
        <p className="dashboard-link-note">
          Release date: {selectedSourceAssembly.release_date || 'unknown'}.
        </p>
        <p className="dashboard-link-note">
          Upstream source: {selectedSourceAssembly.source_name || 'UCSC'}.
        </p>
        <p className="dashboard-link-note">{selectedSourceAssembly.description}</p>
      </div>
    )}
  </AdminModal>
);

export const UploadReferenceModal: React.FC<{
  assemblies: AssemblyOut[];
  inactive: boolean;
  handleReferenceUpload: (e: React.FormEvent) => Promise<void>;
  referenceUpload: ReferenceUploadForm;
  selectedAssemblyStatus: AssemblyReferenceStatusOut | null;
  setActiveModal: SetState<ReferenceModal | null>;
  setReferenceFile: SetState<File | null>;
  setReferenceUpload: SetState<ReferenceUploadForm>;
  uploadError: string | null;
  uploadSuccess: string | null;
}> = ({
  assemblies,
  inactive,
  handleReferenceUpload,
  referenceUpload,
  selectedAssemblyStatus,
  setActiveModal,
  setReferenceFile,
  setReferenceUpload,
  uploadError,
  uploadSuccess,
}) => (
  <AdminModal
    title="Upload reference data"
    onClose={() => setActiveModal(null)}
    inactive={inactive}
  >
    {uploadError && (
      <p className="section-copy" style={{ color: 'var(--color-signature-red-dark)' }}>
        {uploadError}
      </p>
    )}
    {uploadSuccess && (
      <p className="section-copy" style={{ color: 'var(--color-secondary)' }}>
        {uploadSuccess}
      </p>
    )}
    <form onSubmit={handleReferenceUpload} className="field-grid">
      <label className="field-label">
        Assembly
        <select
          value={referenceUpload.assembly_id}
          onChange={(e) =>
            setReferenceUpload((current) => ({
              ...current,
              assembly_id: e.target.value,
            }))
          }
        >
          <option value="">Select assembly</option>
          {assemblies.map((entry) => (
            <option key={entry.id} value={entry.id}>
              {entry.assembly_name} {entry.version}
            </option>
          ))}
        </select>
      </label>
      <label className="field-label">
        Dataset
        <select
          value={referenceUpload.dataset_type}
          onChange={(e) =>
            setReferenceUpload((current) => ({
              ...current,
              dataset_type: e.target.value,
            }))
          }
        >
          <option value="cytobands">Cytobands</option>
          <option value="genes">Genes</option>
          <option value="blacklist">Blacklist</option>
          <option value="clinical_cnvs">Clinical CNVs</option>
          <option value="segmental_duplications">Segmental duplications/LCRs</option>
          <option value="dgv">DGV variants</option>
        </select>
      </label>
      <label className="field-label">
        Reference file
        <input
          type="file"
          accept=".txt,.tsv,.bed,.gz"
          onChange={(e) => setReferenceFile(e.target.files?.[0] || null)}
        />
      </label>
      <button type="submit" className="form-button">
        Upload file
      </button>
    </form>
    <div className="dashboard-link-stack">
      <p className="dashboard-link-note">
        <strong>{datasetCopy[referenceUpload.dataset_type]?.title ?? 'Reference data'}:</strong>{' '}
        {datasetCopy[referenceUpload.dataset_type]?.description ?? 'Upload a reference data file for the selected assembly.'}
      </p>
      {selectedAssemblyStatus && (
        <p className="dashboard-link-note">
          Current assembly status for <strong>{selectedAssemblyStatus.assembly_name}</strong>:
          {' '}cytobands {selectedAssemblyStatus.chromosomes}, genes {selectedAssemblyStatus.genes},
          {' '}blacklist {selectedAssemblyStatus.blacklist_regions}, clinical CNVs {selectedAssemblyStatus.clinical_cnvs},
          {' '}SegDup/LCR {selectedAssemblyStatus.segmental_duplications ?? 0}.
        </p>
      )}
    </div>
  </AdminModal>
);

export const ManualReferenceModal: React.FC<{
  assemblyForm: AssemblyForm;
  handleAssemblySubmit: (e: React.FormEvent) => Promise<void>;
  handleSpeciesSubmit: (e: React.FormEvent) => Promise<void>;
  setActiveModal: SetState<ReferenceModal | null>;
  setAssemblyForm: SetState<AssemblyForm>;
  setSpeciesForm: SetState<SpeciesForm>;
  species: SpeciesOut[];
  speciesForm: SpeciesForm;
}> = ({
  assemblyForm,
  handleAssemblySubmit,
  handleSpeciesSubmit,
  setActiveModal,
  setAssemblyForm,
  setSpeciesForm,
  species,
  speciesForm,
}) => (
  <AdminModal title="Manual entry — species & assembly" onClose={() => setActiveModal(null)}>
    <div className="space-y-4">
    <div className="space-y-3">
    <h3 className="section-title">Add organism manually</h3>
    <form onSubmit={handleSpeciesSubmit} className="field-grid">
      <label className="field-label">
        Scientific name
        <input
          value={speciesForm.name}
          onChange={(e) =>
            setSpeciesForm((current) => ({ ...current, name: e.target.value }))
          }
          placeholder="Homo sapiens"
        />
      </label>
      <label className="field-label">
        Common name
        <input
          value={speciesForm.common_name}
          onChange={(e) =>
            setSpeciesForm((current) => ({ ...current, common_name: e.target.value }))
          }
          placeholder="human"
        />
      </label>
      <label className="field-label">
        Taxonomy id
        <input
          value={speciesForm.tax_id}
          onChange={(e) =>
            setSpeciesForm((current) => ({ ...current, tax_id: e.target.value }))
          }
          placeholder="9606"
        />
      </label>
      <button type="submit" className="form-button">
        Add species
      </button>
    </form>
    </div>

    <div className="space-y-3">
    <h3 className="section-title">Add assembly manually</h3>
    <form onSubmit={handleAssemblySubmit} className="field-grid">
      <label className="field-label">
        Species
        <select
          value={assemblyForm.species_id}
          onChange={(e) =>
            setAssemblyForm((current) => ({
              ...current,
              species_id: e.target.value,
            }))
          }
        >
          <option value="">Select species</option>
          {species.map((entry) => (
            <option key={entry.id} value={entry.id}>
              {entry.name}
            </option>
          ))}
        </select>
      </label>
      <label className="field-label">
        Assembly name
        <input
          value={assemblyForm.assembly_name}
          onChange={(e) =>
            setAssemblyForm((current) => ({
              ...current,
              assembly_name: e.target.value,
            }))
          }
          placeholder="GRCh38"
        />
      </label>
      <label className="field-label">
        Version
        <input
          value={assemblyForm.version}
          onChange={(e) =>
            setAssemblyForm((current) => ({
              ...current,
              version: e.target.value,
            }))
          }
          placeholder="p14"
        />
      </label>
      <label className="field-label">
        Release date
        <input
          type="date"
          value={assemblyForm.release_date}
          onChange={(e) =>
            setAssemblyForm((current) => ({
              ...current,
              release_date: e.target.value,
            }))
          }
        />
      </label>
      <button type="submit" className="form-button">
        Add assembly
      </button>
    </form>
    </div>
    </div>
  </AdminModal>
);
