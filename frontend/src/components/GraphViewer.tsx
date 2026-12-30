import { useRef, useEffect, useMemo } from "react";
import cytoscape, { Core, EventObject } from "cytoscape";
import { GraphData, GraphEdge } from "@/types/ontology";
import {
  createConnectionTool,
  type IConnectionTool,
  type EdgeCreateEvent,
} from "@/components/graph/ConnectionTool";
import {
  createGraphContextMenu,
  type IGraphContextMenu,
  type GraphMenuActions,
} from "@/components/graph/GraphContextMenu";
import { useTheme, type Theme } from "@/lib/theme";
import { INDENT, TREE_EDGES, outlineLayout } from "@/components/graph/outlineLayout";
import "cytoscape-context-menus/cytoscape-context-menus.css";
import { Network } from "lucide-react";

interface GraphViewerProps {
  data: GraphData;
  onNodeSelect: (nodeId: string | null) => void;
  onEdgeCreate?: (event: EdgeCreateEvent) => void;
  menuActions?: GraphMenuActions;
  searchQuery: string;
  editMode: boolean;
  selectedNodeId: string | null;
}

const NODE_COLORS: Record<string, string> = {
  class: "#1d4ed8",
  property: "#15803d",
  individual: "#7e22ce",
  concept: "#b45309",
};

const NODE_SHAPES: Record<string, cytoscape.Css.NodeShape> = {
  class: "roundrectangle",
  property: "cut-rectangle",
  individual: "ellipse",
  concept: "round-rectangle",
};

const EDGE_STYLES: Record<string, { lineColor: string; darkColor?: string; lineStyle: string }> = {
  SUBCLASS_OF: { lineColor: "#374151", darkColor: "#cbd5e1", lineStyle: "solid" },
  HAS_PROPERTY: { lineColor: "#22c55e", lineStyle: "dashed" },
  DOMAIN: { lineColor: "#9ca3af", darkColor: "#94a3b8", lineStyle: "dotted" },
  RANGE: { lineColor: "#9ca3af", darkColor: "#94a3b8", lineStyle: "dotted" },
  RELATED_TO: { lineColor: "#6366f1", darkColor: "#a5b4fc", lineStyle: "solid" },
  EQUIVALENT_TO: { lineColor: "#f59e0b", lineStyle: "solid" },
  DISJOINT_WITH: { lineColor: "#ef4444", lineStyle: "dashed" },
};

const FONT_FAMILY = "Helvetica Neue, Helvetica, sans-serif";
const FONT_SIZE = 12;
/** Top-level classes are larger, so that they can be read with the whole graph in view. */
const TOP_FONT_SIZE = 20;
const MAX_LABEL_WIDTH = 190;
/** With more links than this, a link shows its name only when one of its ends is selected. */
const MAX_NAMED_LINKS = 30;

let measuring: CanvasRenderingContext2D | null = null;

/** The label broken into lines, and the size of a node that holds all of it. */
function fitLabel(label: string, type: string, fontSize: number) {
  measuring ??= document.createElement("canvas").getContext("2d");
  let widest = 0;
  const lines: string[] = [""];
  let line = 0;
  if (measuring) {
    measuring.font = `${fontSize}px ${FONT_FAMILY}`;
    const space = measuring.measureText(" ").width;
    for (const word of label.split(/\s+/)) {
      const width = measuring.measureText(word).width;
      if (line > 0 && line + space + width > (MAX_LABEL_WIDTH * fontSize) / FONT_SIZE) {
        lines.push(word);
        line = width;
      } else {
        lines[lines.length - 1] += (line > 0 ? " " : "") + word;
        line += (line > 0 ? space : 0) + width;
      }
      widest = Math.max(widest, line);
    }
  }
  // The text of an ellipse has less room at the corners.
  const room = type === "individual" ? 1.35 : 1;
  return {
    fontSize,
    lines: lines.join("\n"),
    width: Math.ceil(widest * room) + 24,
    height: Math.ceil(lines.length * fontSize * 1.25 * room) + 12,
  };
}

/** A point between the ends of an edge, in the terms Cytoscape uses. All relative to the source end. */
function between(end: { x: number; y: number }, point: { x: number; y: number }) {
  const length = Math.hypot(end.x, end.y) || 1;
  return {
    weight: (point.x * end.x + point.y * end.y) / (length * length),
    distance: (point.y * end.x - point.x * end.y) / length,
  };
}

/** Where an outline line turns: straight left from the term, then up to its parent. */
function corner(edge: cytoscape.EdgeSingular) {
  const from = edge.source().position();
  const to = edge.target().position();
  const start = from.x - edge.source().data("width") / 2;
  const turn = to.x - edge.target().data("width") / 2 + INDENT / 2;
  const end = { x: turn - start, y: to.y + edge.target().data("height") / 2 - from.y };
  return between(end, { x: end.x, y: 0 });
}

/** The bend of a link inside one column: out to the right, clear of the terms between its ends. */
function bend(edge: cytoscape.EdgeSingular) {
  const from = edge.source().position();
  const to = edge.target().position();
  const start = from.x + edge.source().data("width") / 2;
  const stop = to.x + edge.target().data("width") / 2;
  const end = { x: stop - start, y: to.y - from.y };
  const out = Math.min(160, 50 + Math.abs(end.y) * 0.4);
  return between(end, { x: Math.max(0, end.x) + out, y: end.y / 2 });
}

/** Whether the ends are above one another, so that a straight link would run behind terms. */
function inOneColumn(edge: cytoscape.EdgeSingular) {
  const gap = Math.abs(edge.source().position().x - edge.target().position().x);
  return gap < (edge.source().data("width") + edge.target().data("width")) / 2;
}

/** Show all of *elements*, but do not blow up a few terms to fill the window. */
function fitTo(cy: Core, elements?: cytoscape.CollectionReturnValue) {
  cy.fit(elements, 30);
  if (cy.zoom() > 1.25) {
    cy.zoom(1.25);
    cy.center(elements);
  }
}

/** What stays the same when an edit draws the graph again. */
interface View {
  columns: number;
  nodeCount: number;
  zoom: number;
  pan: cytoscape.Position;
}

/** Colors that depend on what is behind them. Terms look the same in both themes. */
const THEME_COLORS = {
  light: { line: "#9ca3af", name: "#6b7280", background: "#ffffff", quiet: 0.18 },
  dark: { line: "#64748b", name: "#cbd5e1", background: "#090e1a", quiet: 0.3 },
};

function graphStyle(theme: Theme): cytoscape.StylesheetStyle[] {
  const colors = THEME_COLORS[theme];
  const lineColor = (style: { lineColor: string; darkColor?: string }) =>
    (theme === "dark" && style.darkColor) || style.lineColor;

  return [
    {
      selector: "node",
      style: {
        label: "data(lines)",
        "text-valign": "center" as const,
        "text-halign": "center" as const,
        "font-family": FONT_FAMILY,
        "font-size": "data(fontSize)",
        "text-wrap": "wrap" as const,
        "text-max-width": "1000px",
        "line-height": 1.2,
        "min-zoomed-font-size": 4,
        color: "#ffffff",
        width: "data(width)",
        height: "data(height)",
        "background-color": (ele: cytoscape.NodeSingular) =>
          NODE_COLORS[ele.data("type")] || NODE_COLORS.class,
        shape: (ele: cytoscape.NodeSingular) =>
          NODE_SHAPES[ele.data("type")] || NODE_SHAPES.class,
        "border-width": 2,
        "border-color": (ele: cytoscape.NodeSingular) =>
          NODE_COLORS[ele.data("type")] || NODE_COLORS.class,
      },
    },
    {
      selector: "node:selected",
      style: {
        "border-width": 4,
        "border-color": "#eab308",
      },
    },
    {
      selector: "node.highlighted",
      style: {
        "border-width": 3,
        "border-color": "#eab308",
      },
    },
    {
      selector: "node.faded",
      style: {
        opacity: 0.2,
      },
    },
    {
      selector: "edge",
      style: {
        width: 1.5,
        "curve-style": "bezier" as const,
        "arrow-scale": 0.8,
        "target-arrow-shape": "triangle" as const,
        "target-arrow-color": colors.line,
        "line-color": colors.line,
        "font-size": "10px",
        "min-zoomed-font-size": 5,
        "text-rotation": "autorotate" as const,
        color: colors.name,
        "text-background-color": colors.background,
        "text-background-opacity": 0.8,
        "text-background-padding": "2px",
      },
    },
    // Edge type specific styles
    ...Object.entries(EDGE_STYLES).map(([type, style]) => ({
      selector: `edge[edge_type = "${type}"]`,
      style: {
        "line-color": lineColor(style),
        "target-arrow-color": lineColor(style),
        "line-style": style.lineStyle as "solid" | "dashed" | "dotted",
      },
    })),
    // The indentation already says what these links say.
    {
      selector: "edge.tree",
      style: {
        "curve-style": "segments" as const,
        // The types do not know this value yet.
        "edge-distances": "endpoints" as unknown as "node-position",
        "segment-weights": (ele: cytoscape.EdgeSingular) => corner(ele).weight,
        "segment-distances": (ele: cytoscape.EdgeSingular) => corner(ele).distance,
        "source-endpoint": (ele: cytoscape.EdgeSingular) =>
          `${-ele.source().data("width") / 2}px 0px`,
        "target-endpoint": (ele: cytoscape.EdgeSingular) =>
          `${INDENT / 2 - ele.target().data("width") / 2}px ${ele.target().data("height") / 2}px`,
        "target-arrow-shape": "none" as const,
        "line-color": colors.line,
        "line-style": "solid" as const,
      },
    },
    { selector: "edge.link", style: { label: "data(label)" } },
    {
      selector: "edge.beside",
      style: {
        // Their names would lie on top of one another. Selecting a term shows its own.
        label: "",
        "curve-style": "unbundled-bezier" as const,
        "edge-distances": "endpoints" as unknown as "node-position",
        "control-point-weights": (ele: cytoscape.EdgeSingular) => bend(ele).weight,
        "control-point-distances": (ele: cytoscape.EdgeSingular) => bend(ele).distance,
        "source-endpoint": "90deg",
        "target-endpoint": "90deg",
      },
    },
    { selector: "edge.quiet", style: { label: "", opacity: colors.quiet, width: 1 } },
    {
      selector: "edge.active",
      style: { opacity: 1, width: 2.5, "z-index": 10 },
    },
    { selector: "edge.link.active", style: { label: "data(label)" } },
    { selector: "edge.faded", style: { opacity: 0.08 } },
  ];
}

export default function GraphViewer({
  data,
  onNodeSelect,
  onEdgeCreate,
  menuActions,
  searchQuery,
  editMode,
  selectedNodeId,
}: GraphViewerProps) {
  const theme = useTheme((state) => state.theme);
  const containerRef = useRef<HTMLDivElement>(null);
  const cyRef = useRef<Core | null>(null);
  const connectionToolRef = useRef<IConnectionTool | null>(null);
  const contextMenuRef = useRef<IGraphContextMenu | null>(null);
  const viewRef = useRef<View | null>(null);

  // Convert graph data to cytoscape elements
  const elements = useMemo(() => {
    // A column from Auto Ontology is related to the term of its table, and stands below it.
    const kinds = new Map((data.nodes ?? []).map((n) => [n.id, n.from_auto_ontology?.kind]));
    const isColumn = (edge: GraphEdge) =>
      edge.edge_type === "RELATED_TO" &&
      kinds.get(edge.source) === "column" &&
      kinds.get(edge.target) === "term";
    const below = new Set<string>();
    const above = new Set<string>();
    for (const edge of data.edges ?? []) {
      if (!TREE_EDGES.has(edge.edge_type) && !isColumn(edge)) continue;
      below.add(edge.source);
      above.add(edge.target);
    }
    const byName = [...(data.nodes ?? [])].sort(
      (a, b) =>
        a.label.localeCompare(b.label, undefined, { numeric: true }) || (a.id < b.id ? -1 : 1),
    );
    const nodes = byName.map((node) => ({
      data: {
        id: node.id,
        label: node.label || node.uri || node.id,
        type: node.node_type || "class",
        uri: node.uri,
        description: node.description,
        synonyms: (node.synonyms ?? []).join("\n").toLowerCase(),
        ...fitLabel(
          node.label || node.uri || node.id,
          node.node_type || "class",
          above.has(node.id) && !below.has(node.id) ? TOP_FONT_SIZE : FONT_SIZE,
        ),
      },
    }));

    const edges = (data.edges ?? []).map((edge) => ({
      data: {
        id: edge.id || `${edge.source}-${edge.edge_type}-${edge.target}`,
        source: edge.source,
        target: edge.target,
        edge_type: edge.edge_type || "RELATED_TO",
        label: edge.edge_type || "",
        places: isColumn(edge),
      },
    }));

    return { nodes, edges };
  }, [data]);

  // Initialize Cytoscape
  useEffect(() => {
    if (!containerRef.current) return;

    // An edit adds or removes a term or two. Anything more is another graph.
    const last = viewRef.current;
    const view =
      last && Math.abs(last.nodeCount - elements.nodes.length) <= 2 ? last : null;
    const { clientWidth, clientHeight } = containerRef.current;
    const outline = outlineLayout(
      elements.nodes.map((n) => n.data),
      elements.edges.map((e) => e.data),
      clientWidth / Math.max(clientHeight, 1) || 1.6,
      view?.columns,
    );

    const cy = cytoscape({
      container: containerRef.current,
      elements: [...elements.nodes, ...elements.edges],
      style: graphStyle(useTheme.getState().theme),
      layout: { name: "preset", positions: outline.positions, fit: false },
      minZoom: 0.05,
      maxZoom: 4,
      wheelSensitivity: 0.3,
    });

    cyRef.current = cy;

    cy.edges().forEach((edge) => {
      edge.addClass(outline.treeEdges.has(edge.id()) ? "tree" : "link");
    });
    const links = cy.edges(".link");
    links.filter((edge) => edge.source().id() !== edge.target().id() && inOneColumn(edge)).addClass("beside");
    if (links.length > MAX_NAMED_LINKS) links.addClass("quiet");

    // These lines are worked out from where their ends are.
    cy.on("drag", "node", (evt: EventObject) => {
      const lines = (evt.target as cytoscape.NodeSingular).connectedEdges(".tree, .beside");
      // Adding and removing a class makes the style be worked out again.
      lines.toggleClass("moved");
    });

    // Event handlers
    cy.on("tap", "node", (evt: EventObject) => {
      const nodeId = evt.target.id();
      onNodeSelect(nodeId);
    });

    cy.on("tap", (evt: EventObject) => {
      if (evt.target === cy) {
        onNodeSelect(null);
      }
    });

    // Initialize connection tool (starts disabled — editMode effect controls it)
    if (onEdgeCreate) {
      connectionToolRef.current = createConnectionTool(cy, cytoscape, {
        onEdgeCreate,
      });
    }

    // Initialize context menu (starts hidden — editMode effect controls it)
    if (menuActions) {
      contextMenuRef.current = createGraphContextMenu(cy, cytoscape, menuActions);
    }

    if (view) {
      cy.viewport({ zoom: view.zoom, pan: view.pan });
    } else {
      fitTo(cy);
    }

    return () => {
      contextMenuRef.current?.destroy();
      contextMenuRef.current = null;
      connectionToolRef.current?.destroy();
      connectionToolRef.current = null;
      viewRef.current = {
        columns: outline.columns,
        nodeCount: elements.nodes.length,
        zoom: cy.zoom(),
        pan: { ...cy.pan() },
      };
      cy.destroy();
      cyRef.current = null;
    };
    // Only re-create when elements change
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [elements]);

  // Toggle edit-mode tools (connection tool + context menu)
  // Re-run when elements change because the Cytoscape instance (and tools)
  // are recreated — the new tools start disabled and need re-enabling.
  useEffect(() => {
    const connTool = connectionToolRef.current;
    const ctxMenu = contextMenuRef.current;

    if (editMode) {
      connTool?.enable();
      ctxMenu?.enable();
    } else {
      connTool?.disable();
      ctxMenu?.disable();
    }
  }, [editMode, elements]);

  // Handle external node selection
  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;

    cy.nodes().unselect();
    cy.nodes().removeClass("highlighted");
    cy.edges().removeClass("active");

    if (selectedNodeId) {
      const node = cy.getElementById(selectedNodeId);
      if (node.length > 0) {
        node.select();
        node.addClass("highlighted");
        node.connectedEdges().addClass("active");
      }
    }
  }, [selectedNodeId, elements]);

  // Change the colors in place, so that the view stays as it is.
  useEffect(() => {
    cyRef.current?.style(graphStyle(theme));
  }, [theme]);

  // Handle search highlighting
  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;

    const query = searchQuery.trim().toLowerCase();

    if (!query) {
      const wasSearching = cy.elements(".faded").length > 0;
      cy.elements().removeClass("faded");
      if (wasSearching) fitTo(cy);
      return;
    }

    let found = cy.collection();
    cy.batch(() => {
      cy.elements().addClass("faded");

      cy.nodes().forEach((node) => {
        const label = (node.data("label") || "").toLowerCase();
        const id = (node.data("id") || "").toLowerCase();
        if (label.includes(query) || id.includes(query) || node.data("synonyms").includes(query)) {
          found = found.union(node);
          node.removeClass("faded");
          node.connectedEdges().removeClass("faded");
          node.connectedEdges().connectedNodes().removeClass("faded");
        }
      });
    });
    if (found.length > 0) fitTo(cy, found);
  }, [searchQuery, elements]);

  const isEmpty = elements.nodes.length === 0;

  if (isEmpty) {
    return (
      <div className="flex h-full flex-col items-center justify-center text-muted-foreground">
        <Network className="h-12 w-12 opacity-30" />
        <p className="mt-3 text-sm">No graph data to display.</p>
        <p className="text-xs">Upload documents and process the ontology to generate a graph.</p>
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      className="h-full w-full"
      style={{ minHeight: 400 }}
    />
  );
}
