import type React from 'react';
import ModalDialog from '../../components/ModalDialog';

/**
 * A variant card's full list in a dialog (a small variant's transcripts, an SV's genes): its
 * kicker, title and the variant it is of, Close, then what the list puts under them (a summary
 * or a note) and the list's table, which `VariantListTable` holds. ModalDialog gives it Escape,
 * a focus trap and focus restore.
 */
export default function VariantListModal({
  titleId,
  kicker,
  title,
  subtitle,
  onClose,
  children,
}: {
  titleId: string;
  kicker: string;
  title: React.ReactNode;
  subtitle: React.ReactNode;
  onClose: () => void;
  children: React.ReactNode;
}) {
  return (
    <ModalDialog onClose={onClose} labelledBy={titleId} className="modal-surface surface-card variant-list-modal">
      <div className="variant-review-modal-header">
        <div className="variant-review-modal-summary">
          <p className="page-kicker">{kicker}</p>
          <h2 id={titleId} className="catalog-card-title">
            {title}
          </h2>
          <p className="variant-review-modal-subtitle">{subtitle}</p>
        </div>
        <button type="button" className="button-secondary" onClick={onClose}>
          Close
        </button>
      </div>
      {children}
    </ModalDialog>
  );
}

/** The list's table, scrolling within the dialog. */
export const VariantListTable = ({ head, children }: { head: React.ReactNode; children: React.ReactNode }) => (
  <div className="data-table-shell variant-list-modal-table-shell">
    <table className="analysis-table variant-list-modal-table">
      <thead>{head}</thead>
      <tbody>{children}</tbody>
    </table>
  </div>
);
