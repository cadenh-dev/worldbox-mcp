/**
 * Pure dynasty family tree layout algorithm.
 *
 * Mirrors `hub/src/aigod/overlay/tree/layout.py`:
 * - Generations assigned from `edges` via BFS from `rootId` (`root = 0`,
 *   parents negative, children positive).
 * - When more than `maxNodes` (80) exist, keep the nodes closest to the root
 *   by generation (`abs(generation)` ascending, then `generation`, then `actor_id`).
 * - Rows ordered top to bottom (`minGen` to `maxGen`). Within a row, order by
 *   mean `x` of already-placed parents (nodes without placed parents go after
 *   parented nodes), then `actor_id` ascending.
 * - Coordinates: rows spaced `160` px vertically (`y = generation * 160`),
 *   columns centered per row and spaced `220` px horizontally.
 */

export const X_SPACING = 220;
export const Y_SPACING = 160;
export const MAX_NODES = 80;

function compareNumbers(a, b) {
  return a - b;
}

function normalizeEdges(edges, nodeById) {
  const seen = new Set();
  const cleanEdges = [];
  const parentsOf = new Map();
  const childrenOf = new Map();

  for (const raw of edges || []) {
    if (!raw || typeof raw !== "object") {
      continue;
    }
    const parentId = Number(raw.parent_id);
    const childId = Number(raw.child_id);
    if (!Number.isFinite(parentId) || !Number.isFinite(childId)) {
      continue;
    }
    if (parentId === childId || !nodeById.has(parentId) || !nodeById.has(childId)) {
      continue;
    }
    const key = `${parentId}->${childId}`;
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    cleanEdges.push({ parent_id: parentId, child_id: childId });

    if (!parentsOf.has(childId)) {
      parentsOf.set(childId, []);
    }
    parentsOf.get(childId).push(parentId);

    if (!childrenOf.has(parentId)) {
      childrenOf.set(parentId, []);
    }
    childrenOf.get(parentId).push(childId);
  }

  for (const list of parentsOf.values()) {
    list.sort(compareNumbers);
  }
  for (const list of childrenOf.values()) {
    list.sort(compareNumbers);
  }

  return { cleanEdges, parentsOf, childrenOf };
}

function assignGenerations(seedId, nodeById, parentsOf, childrenOf) {
  const generation = new Map();
  generation.set(seedId, 0);
  const queue = [seedId];
  let head = 0;

  while (head < queue.length) {
    const current = queue[head];
    head += 1;
    const gen = generation.get(current);

    for (const parentId of parentsOf.get(current) || []) {
      if (!generation.has(parentId)) {
        generation.set(parentId, gen - 1);
        queue.push(parentId);
      }
    }
    for (const childId of childrenOf.get(current) || []) {
      if (!generation.has(childId)) {
        generation.set(childId, gen + 1);
        queue.push(childId);
      }
    }
  }

  const reachable = new Set(generation.keys());
  for (const actorId of nodeById.keys()) {
    if (!generation.has(actorId)) {
      generation.set(actorId, 0);
    }
  }

  return { generation, reachable };
}

function selectKeptNodes(nodeById, generation, reachable, maxNodes) {
  const total = nodeById.size;
  if (total <= maxNodes) {
    return { keptIds: new Set(nodeById.keys()), hiddenCount: 0 };
  }

  const ordered = Array.from(nodeById.keys()).sort((a, b) => {
    const reachA = reachable.has(a) ? 0 : 1;
    const reachB = reachable.has(b) ? 0 : 1;
    if (reachA !== reachB) {
      return reachA - reachB;
    }
    const absA = Math.abs(generation.get(a));
    const absB = Math.abs(generation.get(b));
    if (absA !== absB) {
      return absA - absB;
    }
    const genA = generation.get(a);
    const genB = generation.get(b);
    if (genA !== genB) {
      return genA - genB;
    }
    return a - b;
  });

  const keptIds = new Set(ordered.slice(0, maxNodes));
  return { keptIds, hiddenCount: total - keptIds.size };
}

function parentSortMetric(actorId, parentsOf, xById) {
  const parents = parentsOf.get(actorId) || [];
  let sum = 0;
  let count = 0;
  for (const parentId of parents) {
    if (xById.has(parentId)) {
      sum += xById.get(parentId);
      count += 1;
    }
  }
  if (count === 0) {
    return { missingParent: 1, avgX: 0 };
  }
  return { missingParent: 0, avgX: sum / count };
}

export function layoutFamilyTree(
  nodes,
  edges,
  rootId,
  {
    maxNodes = MAX_NODES,
    xSpacing = X_SPACING,
    ySpacing = Y_SPACING,
  } = {},
) {
  if (maxNodes < 1) {
    throw new Error("maxNodes must be >= 1");
  }

  const nodeById = new Map();
  for (const raw of nodes || []) {
    if (!raw || typeof raw !== "object") {
      continue;
    }
    const actorId = Number(raw.actor_id);
    if (!Number.isFinite(actorId) || nodeById.has(actorId)) {
      continue;
    }
    nodeById.set(actorId, raw);
  }

  if (nodeById.size === 0) {
    return {
      root_id: rootId,
      nodes: [],
      edges: [],
      hidden_count: 0,
      generations: [],
    };
  }

  const { cleanEdges, parentsOf, childrenOf } = normalizeEdges(edges, nodeById);
  const seedId = nodeById.has(rootId) ? rootId : nodeById.keys().next().value;
  const { generation, reachable } = assignGenerations(seedId, nodeById, parentsOf, childrenOf);
  const { keptIds, hiddenCount } = selectKeptNodes(nodeById, generation, reachable, maxNodes);

  const keptEdges = cleanEdges.filter(
    (edge) => keptIds.has(edge.parent_id) && keptIds.has(edge.child_id),
  );

  const keptParents = new Map();
  for (const edge of keptEdges) {
    if (!keptParents.has(edge.child_id)) {
      keptParents.set(edge.child_id, []);
    }
    keptParents.get(edge.child_id).push(edge.parent_id);
  }

  const genSet = new Set();
  for (const actorId of keptIds) {
    genSet.add(generation.get(actorId));
  }
  const generations = Array.from(genSet).sort(compareNumbers);

  const xById = new Map();
  const positioned = [];

  for (const gen of generations) {
    const rowIds = Array.from(keptIds).filter((actorId) => generation.get(actorId) === gen);
    rowIds.sort((a, b) => {
      const metricA = parentSortMetric(a, keptParents, xById);
      const metricB = parentSortMetric(b, keptParents, xById);
      if (metricA.missingParent !== metricB.missingParent) {
        return metricA.missingParent - metricB.missingParent;
      }
      if (metricA.avgX !== metricB.avgX) {
        return metricA.avgX - metricB.avgX;
      }
      return a - b;
    });

    const count = rowIds.length;
    const y = gen * ySpacing;
    for (let col = 0; col < count; col += 1) {
      const actorId = rowIds[col];
      const x = (col - (count - 1) / 2) * xSpacing;
      xById.set(actorId, x);
      const raw = nodeById.get(actorId);
      const kingdomId =
        typeof raw.kingdom_id === "number" && Number.isFinite(raw.kingdom_id)
          ? raw.kingdom_id
          : null;
      positioned.push({
        actor_id: actorId,
        name: String(raw.name || actorId),
        alive: Boolean(raw.alive ?? true),
        is_king: Boolean(raw.is_king ?? false),
        kingdom_id: kingdomId,
        generation: gen,
        row_index: col,
        x,
        y,
      });
    }
  }

  return {
    root_id: seedId,
    nodes: positioned,
    edges: keptEdges,
    hidden_count: hiddenCount,
    generations,
  };
}
