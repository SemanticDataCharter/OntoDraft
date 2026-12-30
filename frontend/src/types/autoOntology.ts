export type ItemState =
  | "new"
  | "held"
  | "blocked"
  | "in"
  | "changed"
  | "uncertified"
  | "missing"
  | "detached"
  | "removed";

/** A term of Auto Ontology, or an attribute of one that stands for a column. */
export interface AutoOntologyItem {
  id: string;
  kind: "term" | "column";
  parent_id: string | null;
  state: ItemState;
  name: string;
  definition: string;
  /** The text may quote a value of the database, so it is not kept until a person saw it. */
  text_withheld: boolean;
  text_hash: string;
  blocked: string[];
  holds: string[];
  pii_columns: string[];
  columns: string[];
  tables: string[];
  uri: string | null;
  label_here: string;
  definition_here: string;
  same_name: string[];
}

export interface AutoOntologyMatch {
  old_id: string;
  new_id: string | null;
  by_column: boolean;
  detached: boolean;
}

export interface AutoOntologyStatus {
  problem: string | null;
  deployment: string;
  stated_version: string;
  read_at: string | null;
  reading: boolean;
  read_done: number;
  read_total: number;
  error: string;
  warnings: string[];
  items: AutoOntologyItem[];
  matches: AutoOntologyMatch[];
  waiting: number;
  map_columns: number;
  map_not_exported: number;
}

export interface HeldText {
  id: string;
  name: string;
  definition: string;
  synonyms: string[];
  review_hash: string;
}
