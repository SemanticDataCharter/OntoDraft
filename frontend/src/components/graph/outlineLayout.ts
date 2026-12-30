/**
 * Lays an ontology out as outlines: each class with its properties and its
 * subclasses indented below it, in columns that fill the window.
 *
 * A layered layout puts all terms of one level in one row, so a draft of 200
 * terms becomes a strip that nobody can read.
 */

export interface OutlineNode {
  id: string;
  width: number;
  height: number;
}

export interface OutlineEdge {
  id: string;
  source: string;
  target: string;
  edge_type: string;
  /** Places the term below the other one if no relationship of TREE_EDGES does. */
  places?: boolean;
}

export interface Outline {
  /** The centre of each node. */
  positions: Record<string, { x: number; y: number }>;
  /** The edges that the indentation shows: subclass to class, property to domain. */
  treeEdges: Set<string>;
  columns: number;
}

/** The relationships that place a term below another one. */
export const TREE_EDGES = new Set(["SUBCLASS_OF", "BROADER", "DOMAIN"]);

export const INDENT = 28;
const ROW_GAP = 10;
const BLOCK_GAP = 34;
const COLUMN_GAP = 70;
/** A longer outline is broken up, so that one large tree does not fill a single column. */
const MAX_ROWS = 45;

interface Row {
  node: OutlineNode;
  depth: number;
}

/**
 * @param nodes   In the order that terms at one level should have.
 * @param aspect  Width of the window divided by its height.
 * @param columns Number of columns to keep, so that an edit does not move everything.
 */
export function outlineLayout(
  nodes: OutlineNode[],
  edges: OutlineEdge[],
  aspect: number,
  columns?: number,
): Outline {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const { children, parentEdge, roots } = buildForest(nodes, edges, byId);
  const blocks = toBlocks(roots, children, byId);
  const blockOf = new Map(blocks.flatMap((rows, i) => rows.map((r) => [r.node.id, i])));
  const treeEdges = new Set(
    [...parentEdge.values()]
      .filter((e) => blockOf.get(e.source) === blockOf.get(e.target))
      .map((e) => e.id),
  );

  let best = placeInColumns(blocks, columns ?? 1);
  if (columns === undefined) {
    // The number of columns that lets the whole graph be shown largest.
    for (let count = 2; count <= Math.min(blocks.length, 40); count++) {
      const next = placeInColumns(blocks, count);
      if (scale(next, aspect) > scale(best, aspect)) best = next;
    }
  }
  return { positions: best.positions, treeEdges, columns: best.columns };
}

function buildForest(
  nodes: OutlineNode[],
  edges: OutlineEdge[],
  byId: Map<string, OutlineNode>,
) {
  // The database returns edges in any order, and the outline must not depend on it.
  const order = new Map(nodes.map((n, i) => [n.id, i]));
  const place = (id: string) => order.get(id) ?? -1;
  const parentEdge = new Map<string, OutlineEdge>();
  const isAncestor = (id: string, of: string) => {
    for (let at: string | undefined = of; at; at = parentEdge.get(at)?.target) {
      if (at === id) return true;
    }
    return false;
  };
  const ordered = [...edges].sort(
    (a, b) => place(a.source) - place(b.source) || place(a.target) - place(b.target),
  );
  const placing = ordered.filter((e) => TREE_EDGES.has(e.edge_type));
  placing.push(...ordered.filter((e) => e.places && !TREE_EDGES.has(e.edge_type)));
  for (const edge of placing) {
    // The first parent places a term. A loop of parents stays open.
    if (!byId.has(edge.source) || !byId.has(edge.target)) continue;
    if (parentEdge.has(edge.source) || isAncestor(edge.source, edge.target)) continue;
    parentEdge.set(edge.source, edge);
  }

  const children = new Map<string, string[]>();
  const add = (edge: OutlineEdge) =>
    children.set(edge.target, [...(children.get(edge.target) ?? []), edge.source]);
  const placed = [...parentEdge.values()];
  placed.filter((e) => e.edge_type === "DOMAIN").forEach(add);
  placed.filter((e) => e.edge_type !== "DOMAIN").forEach(add);

  return {
    children,
    parentEdge,
    roots: nodes.filter((n) => !parentEdge.has(n.id)).map((n) => n.id),
  };
}

/** One block of rows per root, the longest first. */
function toBlocks(
  roots: string[],
  children: Map<string, string[]>,
  byId: Map<string, OutlineNode>,
): Row[][] {
  const sizes = new Map<string, number>();
  const size = (root: string): number => {
    // Without recursion, because a chain of classes can be long.
    const order = [root];
    for (let i = 0; i < order.length; i++) order.push(...(children.get(order[i]!) ?? []));
    for (const id of order.reverse()) {
      const below = (children.get(id) ?? []).reduce((sum, c) => sum + sizes.get(c)!, 0);
      sizes.set(id, 1 + below);
    }
    return sizes.get(root)!;
  };
  roots.forEach(size);

  const blocks: Row[][] = [];
  const queue = [...roots].sort((a, b) => sizes.get(b)! - sizes.get(a)!);
  while (queue.length > 0) {
    const root = queue.shift()!;
    const rows: Row[] = [];
    const apart: string[] = [];
    const stack = [{ id: root, depth: 0 }];
    while (stack.length > 0) {
      const { id, depth } = stack.pop()!;
      rows.push({ node: byId.get(id)!, depth });
      const below = children.get(id) ?? [];
      const breakUp = sizes.get(id)! > MAX_ROWS;
      const kept = below.filter((c) => !breakUp || sizes.get(c) === 1);
      apart.push(...below.filter((c) => breakUp && sizes.get(c) !== 1));
      for (const c of kept.reverse()) stack.push({ id: c, depth: depth + 1 });
    }
    // Leaves alone can still be too many for one column.
    for (let i = 0; i < rows.length; i += MAX_ROWS) blocks.push(rows.slice(i, i + MAX_ROWS));
    queue.unshift(...apart);
  }
  return blocks;
}

interface Placement {
  positions: Outline["positions"];
  columns: number;
  width: number;
  height: number;
}

function placeInColumns(blocks: Row[][], columns: number): Placement {
  const heights = blocks.map((rows) =>
    rows.reduce((sum, r) => sum + r.node.height + ROW_GAP, rows.length > 1 ? BLOCK_GAP : 0),
  );
  const total = heights.reduce((a, b) => a + b, 0);
  // The lowest height at which the blocks, in order, fit the columns.
  let low = Math.max(0, ...heights);
  let high = total;
  const needed = (limit: number) => {
    let count = 1;
    let used = 0;
    for (const h of heights) {
      if (used > 0 && used + h > limit) {
        count++;
        used = 0;
      }
      used += h;
    }
    return count;
  };
  while (high - low > 1) {
    const middle = (low + high) / 2;
    if (needed(middle) <= columns) high = middle;
    else low = middle;
  }
  const limit = needed(low) <= columns ? low : high;

  const positions: Outline["positions"] = {};
  let left = 0;
  let right = 0;
  let y = 0;
  let height = 0;
  blocks.forEach((rows, i) => {
    if (y > 0 && y + heights[i]! > limit) {
      left = right + COLUMN_GAP;
      y = 0;
    }
    let top = y;
    for (const { node, depth } of rows) {
      const x = left + depth * INDENT;
      positions[node.id] = { x: x + node.width / 2, y: top + node.height / 2 };
      right = Math.max(right, x + node.width);
      top += node.height + ROW_GAP;
    }
    y += heights[i]!;
    height = Math.max(height, y);
  });
  return { positions, columns, width: right, height };
}

function scale(p: Placement, aspect: number): number {
  return Math.min(aspect / p.width, 1 / p.height);
}
