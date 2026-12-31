export interface MatchTerm {
  uri: string;
  label: string;
  node_type: "class" | "property" | "individual" | "concept";
  description: string;
  definition: string;
  synonyms: string[];
}

export interface TermPair {
  own: MatchTerm;
  certified: MatchTerm;
  by_name: boolean;
  /** Why the language model suggested it. Empty without a suggestion. */
  reason: string;
  answer: "" | "different" | "related";
  merged_before: boolean;
  /** Why the two cannot be merged. */
  problem: string;
}

export interface TermMerge {
  id: string;
  term: MatchTerm;
  own_label: string;
  own_uri: string;
  exported: boolean;
  can_undo: boolean;
  /** Taken apart, our own term gets a new address. */
  not_restored_address: boolean;
}

export interface Coverage {
  uri: string;
  label: string;
  node_type: MatchTerm["node_type"];
  where: "both" | "databases" | "here";
  documents: string[];
}

export interface MatchingStatus {
  pairs: TermPair[];
  merges: TermMerge[];
  coverage: Coverage[];
  comparison: {
    host: string;
    model: string;
    own: number;
    certified: number;
    withheld: number;
    running: boolean;
    done: number;
    total: number;
    finished_at: string | null;
    error: string;
  };
}

interface Relationship {
  source: string;
  type: string;
  target: string;
}

export interface MergePreview {
  own: string;
  certified: string;
  hash: string;
  result: MatchTerm;
  replaced_uri: string;
  deprecated: boolean;
  new_synonyms: string[];
  description_from_own: boolean;
  not_kept: Record<string, string>;
  relationships_added: Relationship[];
  relationships_dropped: Relationship[];
}
