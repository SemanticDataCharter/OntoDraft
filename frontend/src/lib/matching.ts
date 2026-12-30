import type { Coverage, MatchTerm, TermPair } from "../types/matching";

export const pairKey = (pair: TermPair) => `${pair.own.uri} ${pair.certified.uri}`;

export const TYPE_NAMES: Record<MatchTerm["node_type"], string> = {
  class: "Class",
  property: "Property",
  individual: "Individual",
  concept: "No type yet",
};

/** One of our own terms can be merged once, so choosing a pair drops its others. */
export function choose(chosen: Set<string>, pair: TermPair, pairs: TermPair[]): Set<string> {
  const next = new Set(chosen);
  if (next.delete(pairKey(pair))) return next;
  for (const other of pairs) if (other.own.uri === pair.own.uri) next.delete(pairKey(other));
  return next.add(pairKey(pair));
}

/** Pairs without an answer first; those the person answered in a list of their own. */
export function sortPairs(pairs: TermPair[]) {
  const open = pairs.filter((p) => !p.answer);
  return {
    byName: open.filter((p) => p.by_name),
    byMeaning: open.filter((p) => !p.by_name),
    answered: pairs.filter((p) => p.answer),
  };
}

export function coverageGroups(coverage: Coverage[]) {
  const of = (where: Coverage["where"]) => coverage.filter((c) => c.where === where);
  return { both: of("both"), databases: of("databases"), here: of("here") };
}
