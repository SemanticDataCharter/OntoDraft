import assert from "node:assert/strict";
import { test } from "node:test";
import {
  addable,
  firstAnswers,
  givenTwice,
  toggle,
  waitingForTerm,
} from "../src/lib/autoOntology.ts";

const item = (id, state, extra = {}) => ({
  id, state, name: id, kind: extra.parent_id ? "column" : "term", parent_id: null, uri: null,
  label_here: "", columns: [], tables: [], blocked: [], holds: [], same_name: [], ...extra,
});
const items = [
  item("invoice", "new"),
  item("due", "new", { parent_id: "invoice" }),
  item("total", "blocked", { parent_id: "invoice" }),
  item("ticket", "in", { uri: "x#Ticket", label_here: "Ticket" }),
  item("subject", "new", { parent_id: "ticket" }),
  item("customer", "held"),
  item("tier", "new", { parent_id: "customer" }),
];

test("a column can be added only with its term, or when the term is here", () => {
  const groups = addable(items);
  assert.deepEqual(
    groups.map((g) => [g.term.id, g.termIncluded, g.columns.map((c) => c.id)]),
    [["invoice", true, ["due"]], ["ticket", false, ["subject"]]],
  );
  assert.deepEqual(waitingForTerm(items).map((i) => i.id), ["tier"]);
});

test("choosing a column chooses its term, and leaving out a term its columns", () => {
  const groups = addable(items);
  const [invoice, due, , , subject] = items;
  let selected = toggle(new Set(), due, groups);
  assert.deepEqual([...selected].sort(), ["due", "invoice"]);
  selected = toggle(selected, invoice, groups);
  assert.equal(selected.size, 0);
  assert.deepEqual([...toggle(selected, subject, groups)], ["subject"]);
});

test("only matches on a column are answered beforehand", () => {
  const answers = firstAnswers([
    { old_id: "a", new_id: "1", by_column: true, detached: false },
    { old_id: "b", new_id: "2", by_column: false, detached: false },
    { old_id: "c", new_id: "3", by_column: true, detached: true },
    { old_id: "d", new_id: null, by_column: false, detached: false },
  ]);
  assert.deepEqual(answers, { a: "1", b: "", c: "", d: "" });
});

test("one new term cannot replace two", () => {
  assert.deepEqual([...givenTwice({ a: "1", b: "1", c: "keep", d: "keep", e: "" })], ["1"]);
});
