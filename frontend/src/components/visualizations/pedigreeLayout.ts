import type { PedRow } from '../../lib/pedigree';
import { isFiniteNumber } from '../../lib/number';
import {
  BLOCK_HORIZONTAL_GAP,
  CHILD_HORIZONTAL_GAP,
  CoupleEdge,
  GEN_VERTICAL_GAP,
  LABEL_GAP,
  LabelHalves,
  LayoutBlock,
  LayoutResult,
  NODE_SIZE,
  NormalizedPedigree,
  ParentInfo,
  PedigreeMember,
  PedigreeRelationship,
  Position,
  SVG_PADDING_BOTTOM,
  SVG_PADDING_TOP,
  SVG_PADDING_X,
  addUnique,
  average,
  blockEndReach,
  estimateLabelWidth,
  labelFontSize,
  mergeSameIndividuals,
  normalizePedigree,
  partnerGap,
  sampleOrder,
  symbolLabel,
} from './pedigreeModel';

const parentIdsFromInfo = (info?: ParentInfo): string[] => {
  if (!info) return [];
  const parents: string[] = [];
  addUnique(parents, info.father);
  addUnique(parents, info.mother);
  info.others.forEach((parentId) => addUnique(parents, parentId));
  return parents;
};

const assignGenerations = (
  normalized: NormalizedPedigree
): Map<string, number> => {
  const generationCache = new Map<string, number>();
  const visiting = new Set<string>();

  const getInitialGeneration = (sampleId: string): number => {
    if (generationCache.has(sampleId)) return generationCache.get(sampleId)!;
    if (visiting.has(sampleId)) return 0;
    visiting.add(sampleId);
    const parents = parentIdsFromInfo(
      normalized.parentInfoByChild.get(sampleId)
    );
    const generation = parents.length
      ? Math.max(
          ...parents.map((parentId) => getInitialGeneration(parentId) + 1)
        )
      : 0;
    visiting.delete(sampleId);
    generationCache.set(sampleId, generation);
    return generation;
  };

  normalized.rows.forEach((row) => getInitialGeneration(row.iid));

  const isAncestor = (ancestorId: string, targetId: string): boolean => {
    const stack = [...(normalized.childrenByParent.get(ancestorId) || [])];
    const seen = new Set<string>();
    while (stack.length) {
      const current = stack.pop()!;
      if (current === targetId) return true;
      if (seen.has(current)) continue;
      seen.add(current);
      stack.push(...(normalized.childrenByParent.get(current) || []));
    }
    return false;
  };

  const maxIterations = normalized.rows.length * 4 + 4;
  for (let iteration = 0; iteration < maxIterations; iteration += 1) {
    let changed = false;

    normalized.coupleEdges.forEach((edge) => {
      if (
        isAncestor(edge.left, edge.right) ||
        isAncestor(edge.right, edge.left)
      )
        return;
      const leftGeneration = generationCache.get(edge.left) ?? 0;
      const rightGeneration = generationCache.get(edge.right) ?? 0;
      const alignedGeneration = Math.max(leftGeneration, rightGeneration);
      if (leftGeneration !== alignedGeneration) {
        generationCache.set(edge.left, alignedGeneration);
        changed = true;
      }
      if (rightGeneration !== alignedGeneration) {
        generationCache.set(edge.right, alignedGeneration);
        changed = true;
      }
    });

    // A member related to the family by an unknown degree, without recorded parents,
    // stands in the generation of the member it is related through.
    normalized.relativeEdges.forEach((edge) => {
      if (parentIdsFromInfo(normalized.parentInfoByChild.get(edge.member)).length) return;
      const anchorGeneration = generationCache.get(edge.anchor) ?? 0;
      if ((generationCache.get(edge.member) ?? 0) < anchorGeneration) {
        generationCache.set(edge.member, anchorGeneration);
        changed = true;
      }
    });

    normalized.parentInfoByChild.forEach((_info, childId) => {
      const parents = parentIdsFromInfo(
        normalized.parentInfoByChild.get(childId)
      );
      if (!parents.length) return;
      const childGeneration = generationCache.get(childId) ?? 0;
      const requiredGeneration =
        Math.max(
          ...parents.map((parentId) => generationCache.get(parentId) ?? 0)
        ) + 1;
      if (childGeneration < requiredGeneration) {
        generationCache.set(childId, requiredGeneration);
        changed = true;
      }
    });

    if (!changed) break;
  }

  normalized.rows.forEach((row) => {
    if (!generationCache.has(row.iid)) {
      generationCache.set(row.iid, 0);
    }
  });

  return generationCache;
};

class DisjointSet {
  private parents = new Map<string, string>();

  constructor(values: string[]) {
    values.forEach((value) => this.parents.set(value, value));
  }

  find(value: string): string {
    const parent = this.parents.get(value);
    if (!parent || parent === value) return value;
    const root = this.find(parent);
    this.parents.set(value, root);
    return root;
  }

  union(left: string, right: string) {
    const leftRoot = this.find(left);
    const rightRoot = this.find(right);
    if (leftRoot !== rightRoot) {
      this.parents.set(rightRoot, leftRoot);
    }
  }
}

const rowSexRank = (row?: PedRow): number => {
  if (row?.sex === '1') return 0;
  if (row?.sex === '2') return 1;
  return 2;
};

const orderBlockMembers = (
  members: string[],
  coupleEdges: CoupleEdge[],
  generations: Map<string, number>,
  rowMap: Map<string, PedRow>,
  rowOrder: Map<string, number>
): string[] => {
  const sortedMembers = [...members].sort(
    (left, right) => sampleOrder(left, rowOrder) - sampleOrder(right, rowOrder)
  );
  if (sortedMembers.length <= 1) return sortedMembers;

  const memberSet = new Set(sortedMembers);
  const adjacency = new Map<string, string[]>();
  sortedMembers.forEach((member) => adjacency.set(member, []));
  coupleEdges.forEach((edge) => {
    if (
      memberSet.has(edge.left) &&
      memberSet.has(edge.right) &&
      generations.get(edge.left) === generations.get(edge.right)
    ) {
      adjacency.get(edge.left)?.push(edge.right);
      adjacency.get(edge.right)?.push(edge.left);
    }
  });

  adjacency.forEach((partners) => {
    partners.sort(
      (left, right) =>
        sampleOrder(left, rowOrder) - sampleOrder(right, rowOrder)
    );
  });

  if (sortedMembers.length === 2) {
    const [left, right] = sortedMembers;
    const arePartners = adjacency.get(left)?.includes(right);
    if (!arePartners) return sortedMembers;
    return [left, right].sort((a, b) => {
      const sexDelta = rowSexRank(rowMap.get(a)) - rowSexRank(rowMap.get(b));
      if (sexDelta !== 0) return sexDelta;
      return sampleOrder(a, rowOrder) - sampleOrder(b, rowOrder);
    });
  }

  const degrees = sortedMembers.map((member) => ({
    member,
    degree: adjacency.get(member)?.length || 0,
  }));
  const isPathLike = degrees.every(({ degree }) => degree <= 2);
  if (isPathLike) {
    const endpoint = [...degrees]
      .filter(({ degree }) => degree <= 1)
      .sort(
        (left, right) =>
          sampleOrder(left.member, rowOrder) -
          sampleOrder(right.member, rowOrder)
      )[0];
    const ordered: string[] = [];
    let current = endpoint?.member || sortedMembers[0];
    let previous: string | undefined;
    while (current && !ordered.includes(current)) {
      ordered.push(current);
      const next = (adjacency.get(current) || []).find(
        (partner) => partner !== previous
      );
      previous = current;
      current = next || '';
    }
    if (ordered.length === sortedMembers.length) return ordered;
  }

  const center = [...degrees].sort((left, right) => {
    if (right.degree !== left.degree) return right.degree - left.degree;
    return (
      sampleOrder(left.member, rowOrder) - sampleOrder(right.member, rowOrder)
    );
  })[0].member;
  const around = sortedMembers.filter((member) => member !== center);
  const splitIndex = Math.ceil(around.length / 2);
  return [...around.slice(0, splitIndex), center, ...around.slice(splitIndex)];
};

/**
 * Where a member related by an unknown degree goes when it stands alone in its block:
 * beside the member it is related through, left of a father (or a male anchor) and
 * right of a mother or of both parents, so its dotted arc stays short and the couple
 * keeps its place over their children.
 */
const relatedBlockOrder = (
  members: string[],
  normalized: NormalizedPedigree,
  generations: Map<string, number>
): number | undefined => {
  if (members.length !== 1) return undefined;
  const [member] = members;
  const anchors = normalized.relativeEdges
    .filter(
      (edge) =>
        edge.member === member &&
        generations.get(edge.anchor) === generations.get(member)
    )
    .map((edge) => edge.anchor);
  if (!anchors.length) return undefined;
  const orders = anchors.map((anchor) => sampleOrder(anchor, normalized.rowOrder));
  const leftOfAnchor =
    anchors.length === 1 && rowSexRank(normalized.rowMap.get(anchors[0])) === 0;
  return leftOfAnchor ? Math.min(...orders) - 0.5 : Math.max(...orders) + 0.5;
};

const buildBlocksByGeneration = (
  normalized: NormalizedPedigree,
  generations: Map<string, number>,
  labelHalves: LabelHalves
): Map<number, LayoutBlock[]> => {
  const idsByGeneration = new Map<number, string[]>();
  normalized.rows.forEach((row) => {
    const generation = generations.get(row.iid) ?? 0;
    const ids = idsByGeneration.get(generation) || [];
    ids.push(row.iid);
    idsByGeneration.set(generation, ids);
  });

  const blocksByGeneration = new Map<number, LayoutBlock[]>();
  idsByGeneration.forEach((ids, generation) => {
    ids.sort(
      (left, right) =>
        sampleOrder(left, normalized.rowOrder) -
        sampleOrder(right, normalized.rowOrder)
    );
    const dsu = new DisjointSet(ids);
    normalized.coupleEdges.forEach((edge) => {
      if (
        ids.includes(edge.left) &&
        ids.includes(edge.right) &&
        generations.get(edge.left) === generation &&
        generations.get(edge.right) === generation
      ) {
        dsu.union(edge.left, edge.right);
      }
    });

    const membersByRoot = new Map<string, string[]>();
    ids.forEach((id) => {
      const root = dsu.find(id);
      const members = membersByRoot.get(root) || [];
      members.push(id);
      membersByRoot.set(root, members);
    });

    const blocks = [...membersByRoot.values()].map((members) => {
      const orderedMembers = orderBlockMembers(
        members,
        normalized.coupleEdges,
        generations,
        normalized.rowMap,
        normalized.rowOrder
      );
      const key = `${generation}:${[...members].sort().join('|')}`;
      const gaps = orderedMembers
        .slice(1)
        .map((member, index) => partnerGap(orderedMembers[index], member, labelHalves));
      const span = gaps.reduce((sum, gap) => sum + gap, 0);
      const offsets: number[] = [];
      let offset = -span / 2;
      orderedMembers.forEach((_, index) => {
        if (index > 0) offset += gaps[index - 1];
        offsets.push(offset);
      });
      return {
        key,
        generation,
        members,
        orderedMembers,
        offsets,
        left: span / 2 + blockEndReach(orderedMembers[0], labelHalves),
        right: span / 2 + blockEndReach(orderedMembers[orderedMembers.length - 1], labelHalves),
        initialOrder:
          relatedBlockOrder(members, normalized, generations) ??
          Math.min(
            ...members.map((member) => sampleOrder(member, normalized.rowOrder))
          ),
      };
    });

    blocks.sort((left, right) => {
      if (left.initialOrder !== right.initialOrder)
        return left.initialOrder - right.initialOrder;
      return left.key.localeCompare(right.key);
    });
    blocksByGeneration.set(generation, blocks);
  });

  return blocksByGeneration;
};

const blockOrderMapsFor = (
  blocksByGeneration: Map<number, LayoutBlock[]>
): Map<number, Map<string, number>> => {
  const orderMaps = new Map<number, Map<string, number>>();
  blocksByGeneration.forEach((blocks, generation) => {
    orderMaps.set(
      generation,
      new Map(blocks.map((block, index) => [block.key, index]))
    );
  });
  return orderMaps;
};

const refineBlockOrdering = (
  normalized: NormalizedPedigree,
  generations: Map<string, number>,
  blocksByGeneration: Map<number, LayoutBlock[]>,
  memberToBlock: Map<string, LayoutBlock>
) => {
  const generationCount =
    Math.max(
      0,
      ...normalized.rows.map((row) => generations.get(row.iid) ?? 0)
    ) + 1;

  const scoreBlocks = (
    blocks: LayoutBlock[],
    scoreFor: (
      block: LayoutBlock,
      orderMaps: Map<number, Map<string, number>>
    ) => number | undefined
  ): LayoutBlock[] => {
    const orderMaps = blockOrderMapsFor(blocksByGeneration);
    return blocks
      .map((block, index) => ({
        block,
        index,
        score: scoreFor(block, orderMaps),
      }))
      .sort((left, right) => {
        if (isFiniteNumber(left.score) && isFiniteNumber(right.score)) {
          const delta = left.score - right.score;
          if (Math.abs(delta) > 0.001) return delta;
        }
        return left.index - right.index;
      })
      .map(({ block }) => block);
  };

  const parentScore = (
    block: LayoutBlock,
    orderMaps: Map<number, Map<string, number>>
  ): number | undefined => {
    const scores: number[] = [];
    block.members.forEach((member) => {
      parentIdsFromInfo(normalized.parentInfoByChild.get(member)).forEach(
        (parentId) => {
          const parentBlock = memberToBlock.get(parentId);
          if (!parentBlock || parentBlock.generation === block.generation)
            return;
          const score = orderMaps
            .get(parentBlock.generation)
            ?.get(parentBlock.key);
          if (score !== undefined) scores.push(score);
        }
      );
    });
    return average(scores);
  };

  const childScore = (
    block: LayoutBlock,
    orderMaps: Map<number, Map<string, number>>
  ): number | undefined => {
    const scores: number[] = [];
    block.members.forEach((member) => {
      (normalized.childrenByParent.get(member) || []).forEach((childId) => {
        const childBlock = memberToBlock.get(childId);
        if (!childBlock || childBlock.generation === block.generation) return;
        const score = orderMaps.get(childBlock.generation)?.get(childBlock.key);
        if (score !== undefined) scores.push(score);
      });
    });
    return average(scores);
  };

  for (let iteration = 0; iteration < 6; iteration += 1) {
    for (let generation = 1; generation < generationCount; generation += 1) {
      const blocks = blocksByGeneration.get(generation);
      if (blocks) {
        blocksByGeneration.set(generation, scoreBlocks(blocks, parentScore));
      }
    }
    for (
      let generation = generationCount - 2;
      generation >= 0;
      generation -= 1
    ) {
      const blocks = blocksByGeneration.get(generation);
      if (blocks) {
        blocksByGeneration.set(generation, scoreBlocks(blocks, childScore));
      }
    }
  }
};

export const layoutPedigree = (
  rows: PedRow[],
  members: PedigreeMember[],
  relationships: PedigreeRelationship[]
): LayoutResult => {
  const merged = mergeSameIndividuals(rows, members, relationships);
  const { samplesOf } = merged;
  const normalized = normalizePedigree(merged.rows, merged.members, merged.relationships);
  if (!normalized.rows.length) {
    return {
      rows: [],
      memberMap: normalized.memberMap,
      samplesOf,
      familyUnits: [],
      coupleEdges: [],
      relativeEdges: [],
      positions: new Map(),
      generationMembers: [],
      generationCount: 0,
      width: 0,
      height: 0,
    };
  }

  const generations = assignGenerations(normalized);
  const generationCount =
    Math.max(
      0,
      ...normalized.rows.map((row) => generations.get(row.iid) ?? 0)
    ) + 1;
  const labelHalves: LabelHalves = new Map(
    normalized.rows.map((row) => [
      row.iid,
      estimateLabelWidth(symbolLabel(samplesOf, row.iid), labelFontSize(normalized.memberMap.get(row.iid))) / 2,
    ])
  );
  const blocksByGeneration = buildBlocksByGeneration(normalized, generations, labelHalves);
  const memberToBlock = new Map<string, LayoutBlock>();
  blocksByGeneration.forEach((blocks) => {
    blocks.forEach((block) => {
      block.members.forEach((member) => memberToBlock.set(member, block));
    });
  });
  refineBlockOrdering(
    normalized,
    generations,
    blocksByGeneration,
    memberToBlock
  );

  const positions = new Map<string, Position>();
  const addDesiredCenter = (
    desiredCenters: Map<string, number[]>,
    block: LayoutBlock | undefined,
    desiredCenter: number
  ) => {
    if (!block || !Number.isFinite(desiredCenter)) return;
    const centers = desiredCenters.get(block.key) || [];
    centers.push(desiredCenter);
    desiredCenters.set(block.key, centers);
  };

  for (let generation = 0; generation < generationCount; generation += 1) {
    const blocks = blocksByGeneration.get(generation) || [];
    const desiredCenters = new Map<string, number[]>();
    const blockOrder = new Map(
      blocks.map((block, index) => [block.key, index])
    );

    normalized.familyUnits.forEach((unit) => {
      const childBlocks = Array.from(
        new Set(
          unit.children
            .filter((childId) => generations.get(childId) === generation)
            .map((childId) => memberToBlock.get(childId))
            .filter((block): block is LayoutBlock => Boolean(block))
        )
      ).sort(
        (left, right) =>
          (blockOrder.get(left.key) ?? 0) - (blockOrder.get(right.key) ?? 0)
      );
      if (!childBlocks.length) return;
      const parentPositions = unit.parents
        .map((parentId) => positions.get(parentId))
        .filter((position): position is Position => Boolean(position));
      const parentCenter = average(
        parentPositions.map((position) => position.x)
      );
      if (!isFiniteNumber(parentCenter)) return;
      childBlocks.forEach((block, index) => {
        const offset =
          (index - (childBlocks.length - 1) / 2) * CHILD_HORIZONTAL_GAP;
        addDesiredCenter(desiredCenters, block, parentCenter + offset);
      });
    });

    let cursor = 0;
    blocks.forEach((block) => {
      const desiredCenter = average(desiredCenters.get(block.key) || []);
      const minimumCenter = cursor + block.left;
      const center = Math.max(desiredCenter ?? minimumCenter, minimumCenter);
      block.orderedMembers.forEach((member, index) => {
        positions.set(member, {
          x: center + block.offsets[index],
          y: generation * GEN_VERTICAL_GAP + SVG_PADDING_TOP,
          generation,
        });
      });
      cursor = center + block.right + BLOCK_HORIZONTAL_GAP;
    });
  }

  // The midpoint of the block's ends, which its reach is measured from (with partners
  // spaced unevenly by their labels, the mean of its members is not).
  const positionedBlockCenter = (block: LayoutBlock): number | undefined => {
    const xs = block.orderedMembers
      .map((member) => positions.get(member)?.x)
      .filter(isFiniteNumber);
    return xs.length ? (Math.min(...xs) + Math.max(...xs)) / 2 : undefined;
  };

  const shiftBlock = (block: LayoutBlock, delta: number) => {
    if (!Number.isFinite(delta) || Math.abs(delta) < 0.001) return;
    block.orderedMembers.forEach((member) => {
      const position = positions.get(member);
      if (position) {
        position.x += delta;
      }
    });
  };

  for (
    let generation = generationCount - 2;
    generation >= 0;
    generation -= 1
  ) {
    const blocks = blocksByGeneration.get(generation) || [];
    if (!blocks.length) continue;
    const desiredCenters = new Map<string, number[]>();

    normalized.familyUnits.forEach((unit) => {
      const childPositions = unit.children
        .map((childId) => positions.get(childId))
        .filter((position): position is Position => Boolean(position));
      if (!childPositions.length) return;
      const childXs = childPositions.map((position) => position.x);
      const childCenter = (Math.min(...childXs) + Math.max(...childXs)) / 2;
      const parentBlocks = new Map<string, LayoutBlock>();
      unit.parents.forEach((parentId) => {
        const parentPosition = positions.get(parentId);
        const parentBlock = memberToBlock.get(parentId);
        if (parentPosition?.generation === generation && parentBlock) {
          parentBlocks.set(parentBlock.key, parentBlock);
        }
      });
      parentBlocks.forEach((block) => {
        addDesiredCenter(desiredCenters, block, childCenter);
      });
    });

    if (!desiredCenters.size) continue;
    const positionedBlocks = blocks
      .map((block) => ({
        block,
        currentCenter: positionedBlockCenter(block),
      }))
      .filter(
        (entry): entry is { block: LayoutBlock; currentCenter: number } =>
          isFiniteNumber(entry.currentCenter)
      )
      .sort((left, right) => left.currentCenter - right.currentCenter);

    let previousRight: number | undefined;
    positionedBlocks.forEach(({ block, currentCenter }) => {
      const targetCenter =
        average(desiredCenters.get(block.key) || []) ?? currentCenter;
      const minimumCenter =
        previousRight === undefined
          ? targetCenter
          : previousRight + BLOCK_HORIZONTAL_GAP + block.left;
      const nextCenter = Math.max(targetCenter, minimumCenter);
      shiftBlock(block, nextCenter - currentCenter);
      previousRight = nextCenter + block.right;
    });
  }

  let minX = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  positions.forEach((position, sampleId) => {
    // A label longer than the side padding leaves room for would be cut off at the edge.
    const reach = Math.max(
      NODE_SIZE / 2,
      Math.ceil((labelHalves.get(sampleId) ?? 0) - SVG_PADDING_X + LABEL_GAP)
    );
    minX = Math.min(minX, position.x - reach);
    maxX = Math.max(maxX, position.x + reach);
    maxY = Math.max(maxY, position.y);
  });
  if (!Number.isFinite(minX)) {
    minX = 0;
    maxX = 0;
    maxY = 0;
  }
  const offsetX = SVG_PADDING_X - minX;
  positions.forEach((position) => {
    position.x += offsetX;
  });

  const generationMembers = Array.from(
    { length: generationCount },
    (_, generation) =>
      [...positions.entries()]
        .filter(([, position]) => position.generation === generation)
        .sort((left, right) => left[1].x - right[1].x)
        .map(([sampleId]) => sampleId)
  );

  return {
    rows: normalized.rows,
    memberMap: normalized.memberMap,
    samplesOf,
    familyUnits: normalized.familyUnits,
    coupleEdges: normalized.coupleEdges,
    relativeEdges: normalized.relativeEdges,
    positions,
    generationMembers,
    generationCount,
    width: maxX - minX + SVG_PADDING_X * 2,
    height: maxY + SVG_PADDING_BOTTOM,
  };
};
