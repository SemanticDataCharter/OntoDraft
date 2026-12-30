import assert from "node:assert/strict";
import { test } from "node:test";
import { outlineLayout } from "../src/components/graph/outlineLayout.ts";

const node = (id, width = 120) => ({ id, width, height: 27 });
const edge = (source, target, edge_type = "SUBCLASS_OF") => ({
  id: `${source}-${edge_type}-${target}`, source, target, edge_type,
});

function check(nodes, edges, aspect = 1.6, columns) {
  const outline = outlineLayout(nodes, edges, aspect, columns);
  const boxes = nodes.map((n) => {
    const p = outline.positions[n.id];
    assert.ok(p, `${n.id} has a place`);
    return { id: n.id, l: p.x - n.width / 2, r: p.x + n.width / 2, t: p.y - n.height / 2, b: p.y + n.height / 2 };
  });
  boxes.sort((a, b) => a.t - b.t);
  boxes.forEach((a, i) => {
    for (const b of boxes.slice(i + 1)) {
      if (b.t >= a.b) break;
      assert.ok(a.r <= b.l || b.r <= a.l, `${a.id} and ${b.id} overlap`);
    }
  });
  const width = Math.max(...boxes.map((b) => b.r));
  const height = Math.max(...boxes.map((b) => b.b));
  return { ...outline, at: outline.positions, width, height };
}

test("properties come first, then subclasses, indented below their class", () => {
  const { at, treeEdges } = check(
    ["Pump", "Gear", "speed"].map((id) => node(id)),
    [edge("Gear", "Pump"), edge("speed", "Pump", "DOMAIN"), edge("speed", "Gear", "RANGE")],
  );
  assert.ok(at.Pump.y < at.speed.y && at.speed.y < at.Gear.y);
  assert.ok(at.Pump.x < at.speed.x && at.speed.x === at.Gear.x);
  assert.deepEqual([...treeEdges].sort(), ["Gear-SUBCLASS_OF-Pump", "speed-DOMAIN-Pump"]);
});

test("a narrower concept is indented below the broader one", () => {
  const { at, treeEdges } = check(["Customer", "Reseller"].map((id) => node(id)), [
    edge("Reseller", "Customer", "BROADER"),
  ]);
  assert.ok(at.Customer.x < at.Reseller.x);
  assert.deepEqual([...treeEdges], ["Reseller-BROADER-Customer"]);
});

test("a term with two parents has one place", () => {
  const { treeEdges } = check(
    ["A", "B", "C"].map((id) => node(id)),
    [edge("C", "A"), edge("C", "B")],
  );
  assert.deepEqual([...treeEdges], ["C-SUBCLASS_OF-A"]);
});

test("the order of the edges does not matter", () => {
  const nodes = ["A", "B", "C", "D", "p"].map((id) => node(id));
  const edges = [edge("C", "A"), edge("C", "B"), edge("D", "A"), edge("p", "D", "DOMAIN"), edge("p", "A", "DOMAIN")];
  assert.deepEqual(check(nodes, edges).at, check(nodes, [...edges].reverse()).at);
});

test("loops and links to missing terms leave no term out", () => {
  check(
    ["A", "B", "C"].map((id) => node(id)),
    [edge("A", "B"), edge("B", "C"), edge("C", "A"), edge("A", "A"), edge("A", "gone")],
  );
});

test("no terms, and one term", () => {
  assert.deepEqual(outlineLayout([], [], 1.6).positions, {});
  check([node("A")], []);
});

const many = Array.from({ length: 600 }, (_, i) => i);
const shapes = {
  "one class with 600 subclasses": many.slice(1).map((i) => edge(`n${i}`, "n0")),
  "one tree, three subclasses each": many.slice(1).map((i) => edge(`n${i}`, `n${Math.floor((i - 1) / 3)}`)),
  "no relationships": [],
};
for (const [name, edges] of Object.entries(shapes)) {
  test(`fills the window: ${name}`, () => {
    const { width, height, columns } = check(many.map((i) => node(`n${i}`)), edges);
    const shape = width / height;
    assert.ok(shape > 0.8 && shape < 3.2, `width / height is ${shape}`);
    assert.ok(columns > 1);
  });
}

test("a very long chain of classes", () => {
  const chain = Array.from({ length: 5000 }, (_, i) => i);
  outlineLayout(chain.map((i) => node(`n${i}`)), chain.slice(1).map((i) => edge(`n${i}`, `n${i - 1}`)), 1.6);
});

test("keeps the number of columns when asked", () => {
  const nodes = many.map((i) => node(`n${i}`));
  const { columns } = check(nodes, []);
  assert.equal(check([...nodes, node("new")], [], 0.9, columns).columns, columns);
});

test("a relationship that places a term yields to a parent", () => {
  const nodes = ["bill", "invoice", "due", "paid"].map((id) => node(id));
  const related = (source) => ({ ...edge(source, "invoice", "RELATED_TO"), places: true });
  const outline = outlineLayout(
    nodes, [related("due"), related("paid"), edge("paid", "bill", "BROADER")], 1.6,
  );
  assert.deepEqual([...outline.treeEdges].sort(), ["due-RELATED_TO-invoice", "paid-BROADER-bill"]);
});
