import React, { useEffect, useMemo, useRef } from 'react';
import * as d3 from 'd3';
import { countOf } from '../../lib/countOf';
import type { PedRow } from '../../lib/pedigree';
import { isAffectedMember, isCarrierStatus } from '../../lib/familyMembers';
import { tissueLabel } from '../../lib/sampleTissue';
import { layoutPedigree } from './pedigreeLayout';
import {
  LayoutResult,
  NODE_SIZE,
  PedigreeMember,
  PedigreeRelationship,
  Position,
  SIBLING_LINE_OFFSET,
  average,
  carrierFillFor,
  isAffectedPhenotype,
  labelFontSize,
  normalizedSexFor,
  symbolLabel,
  trimId,
} from './pedigreeModel';

export interface PedigreeQcStatus {
  status: 'pass' | 'warn' | 'fail';
  label?: string;
}

interface Props {
  rows: PedRow[];
  members?: PedigreeMember[];
  relationships?: PedigreeRelationship[];
  inheritanceModel?: string | null;
  phenotypeSampleIds?: string[];
  highlightedSampleIds?: string[];
  // Per-sample QC roll-up drawn as a ring around the node, apart from the symbol and
  // its clinical fills. The optional label becomes a tooltip.
  qcStatusBySample?: Record<string, PedigreeQcStatus>;
}

// The QC ring tells the verdicts apart by line and glyph as well as colour: a thin solid
// ring and ✓ for pass, a dashed ring and ! for warn, a thick ring and ✕ for fail.
// The symbol itself keeps its black affected fill and carrier-type half-fill, and pass is
// not told from warn by green versus amber alone.
const QC_MARKS: Record<
  PedigreeQcStatus['status'],
  { color: string; width: number; dash: string | null; glyph: string }
> = {
  pass: { color: '#16a34a', width: 1.5, dash: null, glyph: '✓' },
  warn: { color: '#d97706', width: 2, dash: '4 3', glyph: '!' },
  fail: { color: '#dc2626', width: 3, dash: null, glyph: '✕' },
};

const QC_RING_OFFSET = 4;

// The proband's arrow, relative to the symbol's centre: from the lower left up to just outside
// the symbol's left edge, kept above the sample label under the symbol and clear of a partner's
// line at the symbol's middle.
const PROBAND_ARROW = (() => {
  const tip = { x: -NODE_SIZE / 2 - 2, y: NODE_SIZE / 2 - 4 };
  const tail = { x: tip.x - 12, y: tip.y + 7 };
  const length = Math.hypot(tip.x - tail.x, tip.y - tail.y);
  const along = { x: (tip.x - tail.x) / length, y: (tip.y - tail.y) / length };
  const headLength = 6;
  const halfWidth = 3;
  const base = { x: tip.x - along.x * headLength, y: tip.y - along.y * headLength };
  const left = { x: base.x - along.y * halfWidth, y: base.y + along.x * halfWidth };
  const right = { x: base.x + along.y * halfWidth, y: base.y - along.x * halfWidth };
  return {
    tail,
    shaftEnd: base,
    head: `M ${tip.x} ${tip.y} L ${left.x.toFixed(2)} ${left.y.toFixed(2)} L ${right.x.toFixed(2)} ${right.y.toFixed(2)} Z`,
  };
})();

const isConsanguineous = (
  metadata?: Record<string, unknown> | null
): boolean => {
  if (!metadata) return false;
  if (metadata.consanguineous === true) return true;
  const context = String(
    metadata.context || metadata.relationship || ''
  ).toLowerCase();
  return context.includes('consanguin') || context.includes('related');
};

const isAffectedRow = (row: PedRow, member?: PedigreeMember): boolean =>
  isAffectedPhenotype(row.phen) || (member !== undefined && isAffectedMember(member));

/** The samples a symbol draws: its own, or those of the person it stands for. */
const symbolSamples = (layout: LayoutResult, sampleId: string): string[] =>
  layout.samplesOf.get(sampleId) ?? [sampleId];

const QC_RANK: Record<PedigreeQcStatus['status'], number> = { pass: 0, warn: 1, fail: 2 };

/** A symbol's QC: the worst of its samples' (the first sample's reason told first). */
const symbolQc = (
  layout: LayoutResult,
  sampleId: string,
  qcStatusBySample: Record<string, PedigreeQcStatus>,
): PedigreeQcStatus | undefined =>
  symbolSamples(layout, sampleId)
    .map((id) => qcStatusBySample[id])
    .filter((qc): qc is PedigreeQcStatus => qc !== undefined)
    .reduce<PedigreeQcStatus | undefined>(
      (worst, qc) => (worst === undefined || QC_RANK[qc.status] > QC_RANK[worst.status] ? qc : worst),
      undefined,
    );

/**
 * The pedigree's accessible name. `role="img"` hides the per-symbol tooltips from
 * assistive technology, so the name carries what the symbols draw: who is affected, the
 * proband (the arrow), the carriers (the half-fill, which the drawing gives only to an
 * unaffected carrier), the consanguineous couples (the double line), the HPO badges and the QC
 * rings.
 */
const describePedigree = (
  layout: LayoutResult,
  phenotypeSampleIds: string[],
  qcStatusBySample: Record<string, PedigreeQcStatus>
): string => {
  if (!layout.rows.length) return 'Pedigree: no members';
  const phenotypeSampleSet = new Set(phenotypeSampleIds);
  let affected = 0;
  let carriers = 0;
  let withPhenotypes = 0;
  const probands: string[] = [];
  const qcCounts: Record<PedigreeQcStatus['status'], number> = { fail: 0, warn: 0, pass: 0 };
  layout.rows.forEach((row) => {
    const member = layout.memberMap.get(row.iid);
    const isAffected = isAffectedRow(row, member);
    if (member?.role === 'proband') probands.push(row.iid);
    if (isAffected) affected += 1;
    else if (isCarrierStatus(member?.carrier_status)) carriers += 1;
    if (symbolSamples(layout, row.iid).some((sampleId) => phenotypeSampleSet.has(sampleId))) withPhenotypes += 1;
    const qc = symbolQc(layout, row.iid, qcStatusBySample);
    if (qc) qcCounts[qc.status] += 1;
  });
  const consanguineousCouples = layout.coupleEdges.filter((edge) => {
    const left = layout.positions.get(edge.left);
    const right = layout.positions.get(edge.right);
    return (
      !!left && !!right && left.generation === right.generation && isConsanguineous(edge.metadata)
    );
  }).length;

  const relatedMembers = new Set(layout.relativeEdges.map((edge) => edge.member)).size;
  const facts = [
    `${countOf(layout.rows.length, 'member')} in ${countOf(layout.generationCount, 'generation')}`,
    layout.samplesOf.size
      ? `${countOf(layout.samplesOf.size, 'member')} drawn with several samples`
      : null,
    `${affected.toLocaleString()} affected`,
    probands.length ? `proband ${probands.join(', ')} (arrow)` : null,
    carriers ? countOf(carriers, 'carrier') : null,
    consanguineousCouples ? countOf(consanguineousCouples, 'consanguineous couple') : null,
    relatedMembers
      ? `${countOf(relatedMembers, 'member')} related by an unknown degree (dotted)`
      : null,
    withPhenotypes ? `${withPhenotypes.toLocaleString()} with HPO phenotypes` : null,
  ].filter(Boolean);
  const qc = (['fail', 'warn', 'pass'] as const)
    .filter((status) => qcCounts[status] > 0)
    .map((status) => `${qcCounts[status].toLocaleString()} ${status}`);
  return `Pedigree: ${facts.join(', ')}${qc.length ? `; QC: ${qc.join(', ')}` : ''}`;
};

const Pedigree: React.FC<Props> = ({
  rows,
  members = [],
  relationships = [],
  inheritanceModel,
  phenotypeSampleIds = [],
  highlightedSampleIds = [],
  qcStatusBySample = {},
}) => {
  const svgRef = useRef<SVGSVGElement | null>(null);
  // Laid out once for both the drawing and the accessible name.
  const layout = useMemo(
    () => layoutPedigree(rows, members, relationships),
    [rows, members, relationships]
  );
  const chartLabel = useMemo(
    () => describePedigree(layout, phenotypeSampleIds, qcStatusBySample),
    [layout, phenotypeSampleIds, qcStatusBySample]
  );
  // Each sample's tissue, named in its symbol's tooltip: a person drawn with several samples
  // (blood and a muscle biopsy, say) tells them apart there.
  const tissueOf = useMemo(
    () => new Map(members.map((member) => [trimId(member.sample_id), tissueLabel(member.tissue)])),
    [members]
  );

  useEffect(() => {
    const normalizedInheritance = (inheritanceModel || '').trim().toUpperCase();
    const phenotypeSampleSet = new Set(phenotypeSampleIds);
    const highlightedSampleSet = new Set(highlightedSampleIds);
    const svg = d3.select(svgRef.current);
    svg.selectAll('*').remove();
    svg
      .attr('width', layout.width)
      .attr('height', layout.height)
      .attr('data-generation-count', layout.generationCount)
      .attr(
        'data-generation-members',
        JSON.stringify(layout.generationMembers)
      );

    const appendLine = (
      x1: number,
      y1: number,
      x2: number,
      y2: number,
      options: { dashed?: boolean } = {}
    ) => {
      const line = svg
        .append('line')
        .attr('x1', x1)
        .attr('y1', y1)
        .attr('x2', x2)
        .attr('y2', y2)
        .attr('stroke', 'black')
        .attr('stroke-linecap', 'round');
      if (options.dashed) {
        line.attr('stroke-dasharray', '4 4');
      }
      return line;
    };

    const appendPolyline = (
      points: Array<[number, number]>,
      options: { dashed?: boolean } = {}
    ) => {
      const polyline = svg
        .append('polyline')
        .attr('points', points.map(([x, y]) => `${x},${y}`).join(' '))
        .attr('fill', 'none')
        .attr('stroke', 'black')
        .attr('stroke-linecap', 'round')
        .attr('stroke-linejoin', 'round');
      if (options.dashed) {
        polyline.attr('stroke-dasharray', '4 4');
      }
      return polyline;
    };

    layout.coupleEdges.forEach((edge) => {
      const left = layout.positions.get(edge.left);
      const right = layout.positions.get(edge.right);
      if (!left || !right) return;
      const relatedPartners = isConsanguineous(edge.metadata);
      if (left.generation === right.generation) {
        const yOffsets = relatedPartners ? [-3, 3] : [0];
        yOffsets.forEach((offset) => {
          appendLine(left.x, left.y + offset, right.x, right.y + offset);
        });
      } else {
        const midY = (left.y + right.y) / 2;
        appendPolyline(
          [
            [left.x, left.y],
            [left.x, midY],
            [right.x, midY],
            [right.x, right.y],
          ],
          { dashed: true }
        );
      }
    });

    // A member related by an unknown degree: a dotted arc to the member it is related
    // through, with a "?" for the degree, apart from the solid couple line and the
    // dashed line of a couple across generations.
    layout.relativeEdges.forEach((edge) => {
      const anchor = layout.positions.get(edge.anchor);
      const member = layout.positions.get(edge.member);
      if (!anchor || !member) return;
      let d: string;
      let labelX: number;
      let labelY: number;
      if (anchor.generation === member.generation) {
        const top = anchor.y - NODE_SIZE / 2;
        const lift = Math.min(40, 18 + 0.15 * Math.abs(member.x - anchor.x));
        d = `M ${anchor.x} ${top} C ${anchor.x} ${top - lift}, ${member.x} ${top - lift}, ${member.x} ${top}`;
        labelX = (anchor.x + member.x) / 2;
        labelY = top - lift * 0.75 - 3;
      } else {
        d = `M ${anchor.x} ${anchor.y} L ${member.x} ${member.y}`;
        labelX = (anchor.x + member.x) / 2;
        labelY = (anchor.y + member.y) / 2 - 3;
      }
      svg
        .append('path')
        .attr('data-pedigree-relative', `${edge.anchor}|${edge.member}`)
        .attr('d', d)
        .attr('fill', 'none')
        .attr('stroke', 'black')
        .attr('stroke-width', 1.4)
        .attr('stroke-linecap', 'round')
        .attr('stroke-dasharray', '0.1 4');
      svg
        .append('text')
        .attr('data-pedigree-relative-degree', `${edge.anchor}|${edge.member}`)
        .attr('x', labelX)
        .attr('y', labelY)
        .attr('text-anchor', 'middle')
        .attr('font-size', 10)
        .attr('font-weight', 600)
        .text('?')
        .append('title')
        .text(`${edge.member} is related through ${edge.anchor}, by an unknown degree`);
    });

    layout.familyUnits.forEach((unit) => {
      const parentPositions = unit.parents
        .map((parentId) => layout.positions.get(parentId))
        .filter((position): position is Position => Boolean(position));
      const childPositions = unit.children
        .map((childId) => layout.positions.get(childId))
        .filter((position): position is Position => Boolean(position))
        .sort((left, right) => left.x - right.x);
      if (!parentPositions.length || !childPositions.length) return;

      const centerX =
        average(parentPositions.map((position) => position.x)) ??
        parentPositions[0].x;
      const parentGenerations = new Set(
        parentPositions.map((position) => position.generation)
      );
      const sameGenerationParents = parentGenerations.size === 1;
      const maxParentBottomY = Math.max(
        ...parentPositions.map((position) => position.y + NODE_SIZE / 2)
      );
      const minChildTopY = Math.min(
        ...childPositions.map((position) => position.y - NODE_SIZE / 2)
      );
      let connectorY = maxParentBottomY + SIBLING_LINE_OFFSET;
      if (connectorY > minChildTopY - SIBLING_LINE_OFFSET) {
        connectorY = (maxParentBottomY + minChildTopY) / 2;
      }

      if (parentPositions.length >= 2 && sameGenerationParents) {
        appendLine(centerX, parentPositions[0].y, centerX, connectorY);
      } else {
        parentPositions.forEach((parentPosition) => {
          appendLine(
            parentPosition.x,
            parentPosition.y + NODE_SIZE / 2,
            parentPosition.x,
            connectorY
          );
          if (Math.abs(parentPosition.x - centerX) > 0.1) {
            appendLine(parentPosition.x, connectorY, centerX, connectorY);
          }
        });
      }

      if (childPositions.length === 1) {
        const childPosition = childPositions[0];
        if (Math.abs(centerX - childPosition.x) > 0.1) {
          appendLine(centerX, connectorY, childPosition.x, connectorY);
        }
        appendLine(
          childPosition.x,
          connectorY,
          childPosition.x,
          childPosition.y - NODE_SIZE / 2
        );
      } else {
        appendLine(
          childPositions[0].x,
          connectorY,
          childPositions[childPositions.length - 1].x,
          connectorY
        );
        childPositions.forEach((childPosition) => {
          appendLine(
            childPosition.x,
            connectorY,
            childPosition.x,
            childPosition.y - NODE_SIZE / 2
          );
        });
      }
    });

    layout.rows.forEach((row) => {
      const position = layout.positions.get(row.iid);
      if (!position) return;
      const member = layout.memberMap.get(row.iid);
      const rowSex = normalizedSexFor(row, member);
      const affected = isAffectedRow(row, member);
      const carrier = isCarrierStatus(member?.carrier_status);
      const samples = symbolSamples(layout, row.iid);
      const hasPhenotypeAnnotation = samples.some((sampleId) => phenotypeSampleSet.has(sampleId));
      const highlighted = samples.some((sampleId) => highlightedSampleSet.has(sampleId));
      const xLinkedRecessiveFemaleCarrier =
        carrier && normalizedInheritance === 'XLR' && rowSex === '2';
      const qc = symbolQc(layout, row.iid, qcStatusBySample);
      const qcMark = qc ? QC_MARKS[qc.status] : undefined;
      const fill = affected ? 'black' : 'white';
      const stroke = highlighted ? '#b91c1c' : 'black';
      const strokeWidth = highlighted ? 2.4 : 1;
      const generationIndex =
        layout.generationMembers[position.generation]?.indexOf(row.iid) ?? -1;
      const group = svg
        .append('g')
        .attr('data-pedigree-node', row.iid)
        .attr('data-generation', position.generation)
        .attr('data-generation-index', generationIndex)
        .attr('transform', `translate(${position.x}, ${position.y})`);
      if (qc) group.attr('data-qc-status', qc.status);
      // One tooltip for what the label and colours do not say: each sample's tissue, the QC
      // reason, and the carrier type, which the half-fill's colour alone would otherwise carry.
      const tissues = samples.flatMap((sampleId) => {
        const tissue = tissueOf.get(sampleId);
        return tissue ? [`${sampleId}: ${tissue}`] : [];
      });
      const tooltip = [
        tissues.length ? tissues.join(', ') : null,
        qc ? qc.label || `QC: ${qc.status}` : null,
        carrier && !affected
          ? `Carrier${member?.carrier_type ? ` (${member.carrier_type})` : ''}`
          : null,
      ].filter(Boolean);
      if (tooltip.length) group.append('title').text(tooltip.join(' · '));

      const appendCarrierFill = () => {
        if (!carrier || affected) return;
        const cFill = carrierFillFor(member?.carrier_type);

        if (rowSex === '1') {
          // Male: draw left half of the square
          group
            .append('rect')
            .attr('x', -NODE_SIZE / 2)
            .attr('y', -NODE_SIZE / 2)
            .attr('width', NODE_SIZE / 2)
            .attr('height', NODE_SIZE)
            .attr('fill', cFill)
            .attr('stroke', 'none');
        } else if (rowSex === '2') {
          if (xLinkedRecessiveFemaleCarrier && !affected) {
            // XLR female: special convention is a dot in the middle
            group
              .append('circle')
              .attr('cx', 0)
              .attr('cy', 0)
              .attr('r', NODE_SIZE / 4)
              .attr('fill', cFill)
              .attr('stroke', 'none');
          } else {
            // Autosomal female: draw left semi-circle
            const r = NODE_SIZE / 2;
            const semiCirclePath = `M 0,${r} A ${r},${r} 0 0,1 0,${-r} Z`;
            group
              .append('path')
              .attr('d', semiCirclePath)
              .attr('fill', cFill)
              .attr('stroke', 'none');
          }
        } else {
          // Sex unknown: draw left half of the diamond
          const r = NODE_SIZE / 2;
          const halfDiamondPath = `M 0,${-r} L ${-r},0 L 0,${r} Z`;
          group
            .append('path')
            .attr('d', halfDiamondPath)
            .attr('fill', cFill)
            .attr('stroke', 'none');
        }
      };

      if (highlighted) {
        group
          .append('circle')
          .attr('data-phenotype-highlight', row.iid)
          .attr('cx', 0)
          .attr('cy', 0)
          .attr('r', NODE_SIZE / 2 + 8)
          .attr('fill', 'rgba(185, 28, 28, 0.12)')
          .attr('stroke', '#b91c1c')
          .attr('stroke-width', 1.6);
      }

      if (rowSex === '1') {
        group
          .append('rect')
          .attr('x', -NODE_SIZE / 2)
          .attr('y', -NODE_SIZE / 2)
          .attr('width', NODE_SIZE)
          .attr('height', NODE_SIZE)
          .attr('fill', fill)
          .attr('stroke', stroke)
          .attr('stroke-width', strokeWidth);
      } else if (rowSex === '2') {
        group
          .append('circle')
          .attr('cx', 0)
          .attr('cy', 0)
          .attr('r', NODE_SIZE / 2)
          .attr('fill', fill)
          .attr('stroke', stroke)
          .attr('stroke-width', strokeWidth);
      } else {
        const diamondPath =
          `M0 ${-NODE_SIZE / 2} ` +
          `L${NODE_SIZE / 2} 0 ` +
          `L0 ${NODE_SIZE / 2} ` +
          `L${-NODE_SIZE / 2} 0 Z`;
        group
          .append('path')
          .attr('d', diamondPath)
          .attr('fill', fill)
          .attr('stroke', stroke)
          .attr('stroke-width', strokeWidth);
      }

      appendCarrierFill();

      if (member?.role === 'fetus') {
        // A pregnancy's fetus: a "P" in its symbol, as the pedigree nomenclature draws a pregnancy
        // (Bennett et al. 2008).
        group
          .append('text')
          .attr('data-fetus', row.iid)
          .attr('text-anchor', 'middle')
          .attr('dominant-baseline', 'central')
          .attr('font-size', 9)
          .attr('font-weight', 700)
          .attr('fill', fill === 'white' ? stroke : 'white')
          .text('P');
      }

      if (qc && qcMark) {
        // The ring follows the symbol's shape, QC_RING_OFFSET outside it.
        const half = NODE_SIZE / 2 + QC_RING_OFFSET;
        const ring = group.append<SVGElement>(
          rowSex === '1' ? 'rect' : rowSex === '2' ? 'circle' : 'path',
        );
        if (rowSex === '1') {
          ring.attr('x', -half).attr('y', -half).attr('width', half * 2).attr('height', half * 2);
        } else if (rowSex === '2') {
          ring.attr('cx', 0).attr('cy', 0).attr('r', half);
        } else {
          const tip = NODE_SIZE / 2 + QC_RING_OFFSET * Math.SQRT2;
          ring.attr('d', `M0 ${-tip} L${tip} 0 L0 ${tip} L${-tip} 0 Z`);
        }
        ring
          .attr('data-qc-ring', qc.status)
          .attr('fill', 'none')
          .attr('stroke', qcMark.color)
          .attr('stroke-width', qcMark.width)
          .attr('stroke-dasharray', qcMark.dash);
        const badge = group
          .append('g')
          .attr('data-qc-glyph', qc.status)
          .attr('transform', `translate(${-NODE_SIZE / 2 - 6}, ${-NODE_SIZE / 2 - 4})`);
        badge
          .append('circle')
          .attr('r', 5.5)
          .attr('fill', qcMark.color)
          .attr('stroke', 'white')
          .attr('stroke-width', 1.2);
        badge
          .append('text')
          .attr('text-anchor', 'middle')
          .attr('dominant-baseline', 'central')
          .attr('font-size', 8)
          .attr('font-weight', 700)
          .attr('fill', 'white')
          .text(qcMark.glyph);
      }

      if (member?.role === 'proband') {
        // The proband: an arrow with a P at the symbol's lower left, as the pedigree nomenclature
        // marks the person the family was ascertained through (Bennett et al. 2008).
        const marker = group.append('g').attr('data-proband-arrow', row.iid);
        marker.append('title').text('Proband');
        marker
          .append('line')
          .attr('x1', PROBAND_ARROW.tail.x)
          .attr('y1', PROBAND_ARROW.tail.y)
          .attr('x2', PROBAND_ARROW.shaftEnd.x)
          .attr('y2', PROBAND_ARROW.shaftEnd.y)
          .attr('stroke', 'black')
          .attr('stroke-width', 1.4);
        marker.append('path').attr('d', PROBAND_ARROW.head).attr('fill', 'black');
        marker
          .append('text')
          .attr('x', PROBAND_ARROW.tail.x - 2)
          .attr('y', PROBAND_ARROW.tail.y)
          .attr('text-anchor', 'end')
          .attr('font-size', 9)
          .attr('font-weight', 700)
          .text('P');
      }

      if (hasPhenotypeAnnotation) {
        group
          .append('circle')
          .attr('data-phenotype-badge', row.iid)
          .attr('cx', NODE_SIZE / 2 + 6)
          .attr('cy', -NODE_SIZE / 2 - 4)
          .attr('r', 4.5)
          .attr('fill', '#dc2626')
          .attr('stroke', 'white')
          .attr('stroke-width', 1.4)
          .append('title')
          .text('HPO phenotype annotation');
      }

      group
        .append('text')
        .attr('data-pedigree-label', row.iid)
        .attr('x', 0)
        .attr('y', NODE_SIZE)
        .attr('text-anchor', 'middle')
        .attr('font-size', labelFontSize(member))
        .text(symbolLabel(layout.samplesOf, row.iid));
    });
  }, [layout, inheritanceModel, phenotypeSampleIds, highlightedSampleIds, qcStatusBySample, tissueOf]);

  return <svg ref={svgRef} className="pedigree-svg" role="img" aria-label={chartLabel} />;
};

// Memoized: the layout effect is expensive (D3 layout + full SVG clear/redraw),
// so skip re-rendering when callers pass referentially-stable props.
export default React.memo(Pedigree);
