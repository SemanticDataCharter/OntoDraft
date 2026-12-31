import assert from "node:assert/strict";
import { test } from "node:test";
import { choose, coverageGroups, pairKey, sortPairs } from "../src/lib/matching.ts";

const pair = (own, certified, extra = {}) => ({
  own: { uri: own }, certified: { uri: certified }, by_name: true, answer: "", ...extra,
});

test("one of our own terms can be chosen for one certified term only", () => {
  const pairs = [pair("a", "1"), pair("a", "2"), pair("b", "1")];
  let chosen = choose(new Set(), pairs[0], pairs);
  chosen = choose(chosen, pairs[2], pairs);
  assert.deepEqual([...chosen].sort(), [pairKey(pairs[0]), pairKey(pairs[2])]);
  chosen = choose(chosen, pairs[1], pairs);
  assert.deepEqual([...chosen].sort(), [pairKey(pairs[1]), pairKey(pairs[2])]);
  assert.equal(choose(chosen, pairs[1], pairs).size, 1);
});

test("an answered pair leaves the lists to answer", () => {
  const { byName, byMeaning, answered } = sortPairs([
    pair("a", "1"), pair("b", "1", { by_name: false }), pair("c", "1", { answer: "different" }),
  ]);
  assert.deepEqual([byName, byMeaning, answered].map((l) => l.map((p) => p.own.uri)), [["a"], ["b"], ["c"]]);
});

test("every term is in one coverage group", () => {
  const groups = coverageGroups([{ where: "both" }, { where: "here" }, { where: "databases" }, { where: "here" }]);
  assert.deepEqual([groups.both.length, groups.databases.length, groups.here.length], [1, 1, 2]);
});
