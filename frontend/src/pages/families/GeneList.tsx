import React from 'react';

// A list as long as a panel of a few hundred genes is open; a longer one opens on request.
const GENES_LISTED_OPEN = 300;

/** Genes of a panel under what is said of them, with their number; nothing without a gene. */
const GeneList: React.FC<{ title: string; genes: string[] }> = ({ title, genes }) =>
  genes.length ? (
    <details open={genes.length <= GENES_LISTED_OPEN}>
      <summary>
        {title} ({genes.length.toLocaleString()})
      </summary>
      <p>{genes.join(', ')}</p>
    </details>
  ) : null;

export default GeneList;
