import type { AutoOntologyItem, AutoOntologyMatch } from "../types/autoOntology";

/** A term and those of its columns that belong in the same list. */
export interface Group {
  term: AutoOntologyItem;
  /** False when the term is only a heading, because it is here already. */
  termIncluded: boolean;
  columns: AutoOntologyItem[];
}

const isHere = (item?: AutoOntologyItem) => Boolean(item?.uri && item.label_here);
const canAdd = (item?: AutoOntologyItem) => item?.state === "new" || item?.state === "removed";

/** Where an item comes from, such as "shop.crm.customer.email". */
export const place = (item: AutoOntologyItem) =>
  (item.kind === "column" ? item.columns[0] : item.tables.join(", ")) ?? "";

export const nameOf = (item: AutoOntologyItem) => item.name || item.label_here || place(item);

export function group(
  items: AutoOntologyItem[],
  belongs: (item: AutoOntologyItem) => boolean,
): Group[] {
  const chosen = items.filter(belongs);
  const byId = new Map(items.map((item) => [item.id, item]));
  const groups = new Map<string, Group>();
  const of = (term: AutoOntologyItem) => {
    if (!groups.has(term.id)) {
      groups.set(term.id, { term, termIncluded: belongs(term), columns: [] });
    }
    return groups.get(term.id)!;
  };
  for (const item of chosen) {
    const parent = item.parent_id ? byId.get(item.parent_id) : undefined;
    if (item.kind === "term") of(item);
    else if (parent) of(parent).columns.push(item);
    else groups.set(item.id, { term: item, termIncluded: true, columns: [] });
  }
  return [...groups.values()].sort((a, b) => nameOf(a.term).localeCompare(nameOf(b.term)));
}

/** What can be added now: a column needs its term, here already or added with it. */
export function addable(items: AutoOntologyItem[]): Group[] {
  const byId = new Map(items.map((item) => [item.id, item]));
  return group(items, (item) => {
    if (!canAdd(item)) return false;
    if (item.kind === "term") return true;
    const parent = item.parent_id ? byId.get(item.parent_id) : undefined;
    return isHere(parent) || canAdd(parent);
  });
}

/** Columns that are fine themselves and wait for a term that is not. */
export function waitingForTerm(items: AutoOntologyItem[]): AutoOntologyItem[] {
  const ready = new Set(addable(items).flatMap((g) => g.columns.map((c) => c.id)));
  return items.filter((item) => item.kind === "column" && canAdd(item) && !ready.has(item.id));
}

/** Choosing a column chooses its term, and leaving out a term leaves out its columns. */
export function toggle(selected: Set<string>, item: AutoOntologyItem, groups: Group[]): Set<string> {
  const next = new Set(selected);
  const its = groups.find((g) => g.term.id === item.id || g.columns.includes(item));
  if (next.has(item.id)) {
    next.delete(item.id);
    if (item.id === its?.term.id) its.columns.forEach((c) => next.delete(c.id));
  } else {
    next.add(item.id);
    if (its?.termIncluded) next.add(its.term.id);
  }
  return next;
}

export const KEEP = "keep";

/** Only matches on a column are answered beforehand. A person confirms them all. */
export function firstAnswers(matches: AutoOntologyMatch[]): Record<string, string> {
  return Object.fromEntries(
    matches.map((m) => [m.old_id, m.by_column && !m.detached && m.new_id ? m.new_id : ""]),
  );
}

/** Which new items were given to more than one old one. */
export function givenTwice(answers: Record<string, string>): Set<string> {
  const seen = new Set<string>();
  const twice = new Set<string>();
  for (const answer of Object.values(answers)) {
    if (!answer || answer === KEEP) continue;
    (seen.has(answer) ? twice : seen).add(answer);
  }
  return twice;
}

const REASONS: Record<string, string> = {
  not_certified: "Not certified",
  no_definition: "No definition",
  placeholder: "A placeholder: Auto Ontology could not draft it",
  placeholder_unknown: "The token may not say whether it is a placeholder",
  no_column: "Names no column",
};

export function why(item: AutoOntologyItem): string {
  return item.blocked.map((reason) => REASONS[reason] ?? reason).join(". ");
}

export function whyHeld(item: AutoOntologyItem): string {
  const reasons = [];
  if (item.holds.includes("quotes_a_value")) reasons.push("The text quotes a value from the database");
  if (item.holds.includes("pii")) {
    reasons.push(
      item.kind === "column"
        ? "Tagged as personal data (PII)"
        : `Has columns tagged as personal data (PII): ${item.pii_columns.join(", ") || "see Auto Ontology"}`,
    );
  }
  return reasons.join(". ");
}
