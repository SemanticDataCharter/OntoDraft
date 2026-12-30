import { useState, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import { AlertTriangle, ArrowLeft, Loader2, Sparkles } from "lucide-react";
import { toast } from "sonner";
import {
  useAnswer,
  useCompare,
  useMatching,
  useMerge,
  usePreview,
  useTakeApart,
} from "@/api/matching";
import { useOntology } from "@/api/ontologies";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { choose, coverageGroups, pairKey, sortPairs, TYPE_NAMES } from "@/lib/matching";
import type {
  Coverage,
  MatchingStatus,
  MatchTerm,
  MergePreview,
  TermMerge,
  TermPair,
} from "@/types/matching";

const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const failed = (error: Error) => toast.error(error.message);

const Muted = ({ children }: { children: ReactNode }) => (
  <p className="break-words text-sm text-muted-foreground">{children}</p>
);

function Problem({ children }: { children: ReactNode }) {
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-md border bg-red-50 px-4 py-3 text-sm dark:bg-red-950"
    >
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
      <div className="min-w-0 break-words">{children}</div>
    </div>
  );
}

export default function MatchTerms() {
  const { id = "" } = useParams<{ id: string }>();
  const { data: ontology } = useOntology(id);
  const { data: status, error } = useMatching(id);

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <Link
          to={`/ontologies/${id}`}
          className="inline-flex items-center text-sm text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="mr-1.5 h-4 w-4" />
          Back to the graph{ontology && ` of ${ontology.name}`}
        </Link>
        <h1 className="mt-2 text-2xl font-bold tracking-tight">Match terms</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Your own terms beside the ones certified in Auto Ontology. You decide which mean the same.
        </p>
      </div>
      {error && <Problem>{error.message}</Problem>}
      {!status && !error && <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />}
      {status && <Lists id={id} status={status} />}
    </div>
  );
}

function Lists({ id, status }: { id: string; status: MatchingStatus }) {
  const { byName, byMeaning, answered } = sortPairs(status.pairs);
  const lists: [string, string, number, ReactNode][] = [
    [
      "name",
      "Same name",
      byName.length,
      <Pairs key="n" id={id} pairs={byName} empty="No pair with the same name is waiting for an answer." />,
    ],
    [
      "meaning",
      "Same meaning",
      byMeaning.length,
      <div key="m" className="space-y-4">
        <Comparison id={id} status={status} />
        {byMeaning.length > 0 && <Pairs id={id} pairs={byMeaning} empty="" />}
      </div>,
    ],
    [
      "answered",
      "Answered",
      answered.length + status.merges.length,
      <Answered key="a" id={id} pairs={answered} merges={status.merges} />,
    ],
    ["coverage", "Coverage", status.coverage.length, <CoverageView key="c" coverage={status.coverage} />],
  ];
  return (
    <Tabs defaultValue="name">
      <TabsList className="h-auto flex-wrap justify-start">
        {lists.map(([name, title, n]) => (
          <TabsTrigger key={name} value={name}>
            {title}
            <span className="ml-1.5 text-xs text-muted-foreground">{n}</span>
          </TabsTrigger>
        ))}
      </TabsList>
      {lists.map(([name, , , content]) => (
        <TabsContent key={name} value={name} className="mt-4">
          {content}
        </TabsContent>
      ))}
    </Tabs>
  );
}

function Term({ title, term }: { title: string; term: MatchTerm }) {
  return (
    <div className="min-w-0 break-words text-sm">
      <p className="text-xs text-muted-foreground">
        {title} · {TYPE_NAMES[term.node_type]}
      </p>
      <p className="font-medium">{term.label}</p>
      {term.synonyms.length > 0 && <Muted>Also: {term.synonyms.join(", ")}</Muted>}
      <p>{term.definition || term.description || "No description"}</p>
    </div>
  );
}

function Pairs({ id, pairs, empty }: { id: string; pairs: TermPair[]; empty: string }) {
  const preview = usePreview(id);
  const answer = useAnswer(id);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [seen, setSeen] = useState<MergePreview[] | null>(null);
  const chosen = pairs.filter((p) => picked.has(pairKey(p)));
  const mergeable = chosen.length > 0 && chosen.every((p) => !p.problem);

  if (pairs.length === 0) return <Muted>{empty}</Muted>;

  const say = (value: TermPair["answer"]) =>
    answer.mutate(
      { pairs: chosen, answer: value },
      {
        onSuccess: (d) => {
          setPicked(new Set());
          toast.success(`Saved ${count(d.count, "answer")}`);
        },
        onError: failed,
      },
    );
  return (
    <>
      <div className="flex flex-wrap items-center gap-3 pb-4">
        <Button
          size="sm"
          disabled={!mergeable || preview.isPending}
          onClick={() => preview.mutate(chosen, { onSuccess: setSeen, onError: failed })}
        >
          {preview.isPending && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
          Same meaning: preview the merge
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={chosen.length === 0 || answer.isPending}
          onClick={() => say("different")}
        >
          Different
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={chosen.length === 0 || answer.isPending}
          onClick={() => say("related")}
        >
          Different, but related
        </Button>
        <Muted>{chosen.length ? `${chosen.length} chosen` : "Choose the pairs to answer."}</Muted>
      </div>
      <div className="divide-y rounded-md border">
        {pairs.map((pair) => (
          <label
            key={pairKey(pair)}
            className="flex cursor-pointer items-start gap-3 px-4 py-3 hover:bg-muted/50"
          >
            <input
              type="checkbox"
              aria-label={`${pair.own.label} and ${pair.certified.label}`}
              checked={picked.has(pairKey(pair))}
              onChange={() => setPicked(choose(picked, pair, pairs))}
              className="mt-0.5 h-4 w-4 shrink-0 rounded border-input"
            />
            <div className="min-w-0 flex-1 space-y-2">
              <div className="grid gap-4 sm:grid-cols-2">
                <Term title="Yours" term={pair.own} />
                <Term title="Certified" term={pair.certified} />
              </div>
              {pair.reason && <Muted>The language model: {pair.reason}</Muted>}
              {pair.merged_before && <Muted>You merged these two before.</Muted>}
              {pair.problem && (
                <p className="text-sm text-amber-700 dark:text-amber-300">
                  {pair.problem} To merge them, give them the same type first.
                </p>
              )}
            </div>
          </label>
        ))}
      </div>
      {seen && (
        <Preview
          id={id}
          seen={seen}
          pairs={chosen}
          onClose={(done) => {
            setSeen(null);
            if (done) setPicked(new Set());
          }}
        />
      )}
    </>
  );
}

function Preview({
  id,
  seen,
  pairs,
  onClose,
}: {
  id: string;
  seen: MergePreview[];
  pairs: TermPair[];
  onClose: (done: boolean) => void;
}) {
  const merge = useMerge(id);
  const ownLabel = (p: MergePreview) => pairs.find((x) => x.own.uri === p.own)?.own.label ?? p.own;
  return (
    <Dialog open onOpenChange={(open) => !open && !merge.isPending && onClose(false)}>
      <DialogContent className="max-h-[85vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{count(seen.length, "merge")} to confirm</DialogTitle>
          <DialogDescription>
            Each pair becomes one term. You can take a merge apart later.
          </DialogDescription>
        </DialogHeader>
        <div className="divide-y rounded-md border">
          {seen.map((p) => (
            <div key={`${p.own} ${p.certified}`} className="space-y-2 break-words px-4 py-3 text-sm">
              <p>
                <span className="font-medium">{ownLabel(p)}</span> becomes part of{" "}
                <span className="font-medium">{p.result.label}</span>
              </p>
              <Lines title="Definition">{p.result.definition || "None"}</Lines>
              <Lines title="Type">{TYPE_NAMES[p.result.node_type]}</Lines>
              {p.new_synonyms.length > 0 && (
                <Lines title="Synonyms it gets">{p.new_synonyms.join(", ")}</Lines>
              )}
              {p.description_from_own && (
                <Lines title="Description, from yours">{p.result.description}</Lines>
              )}
              <Lines title="Address that stays">{p.result.uri}</Lines>
              <Lines title="Address that leads to it">
                {p.replaced_uri}
                {p.deprecated && ". It was exported, so exports list it as deprecated and name the new one."}
              </Lines>
              {p.relationships_added.length > 0 && (
                <Lines title="Relationships it gets">
                  <Relationships of={p.relationships_added} />
                </Lines>
              )}
              {p.relationships_dropped.length > 0 && (
                <Lines title="Relationships left out, because they would not make sense" warn>
                  <Relationships of={p.relationships_dropped} />
                </Lines>
              )}
              {Object.entries(p.not_kept).map(([what, text]) => (
                <Lines key={what} title={`Your ${what}, not kept`} warn>
                  {text}
                </Lines>
              ))}
            </div>
          ))}
        </div>
        <DialogFooter>
          <Button variant="outline" disabled={merge.isPending} onClick={() => onClose(false)}>
            Cancel
          </Button>
          <Button
            disabled={merge.isPending}
            onClick={() =>
              merge.mutate(seen, {
                onSuccess: (d) => {
                  toast.success(`Merged ${count(d.count, "pair")}`);
                  onClose(true);
                },
                onError: (error) => {
                  failed(error);
                  onClose(false);
                },
              })
            }
          >
            {merge.isPending && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
            Merge {seen.length > 1 ? seen.length : ""}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function Lines({ title, warn, children }: { title: string; warn?: boolean; children: ReactNode }) {
  return (
    <div>
      <p className={warn ? "text-xs text-amber-700 dark:text-amber-300" : "text-xs text-muted-foreground"}>
        {title}
      </p>
      <div className="break-words">{children}</div>
    </div>
  );
}

const Relationships = ({ of }: { of: MergePreview["relationships_added"] }) => (
  <ul>
    {of.map((r) => (
      <li key={`${r.source} ${r.type} ${r.target}`}>
        {r.source} <span className="text-muted-foreground">{r.type}</span> {r.target}
      </li>
    ))}
  </ul>
);

function Comparison({ id, status }: { id: string; status: MatchingStatus }) {
  const compare = useCompare(id);
  const c = status.comparison;
  const nothing = c.own === 0 || c.certified === 0;
  return (
    <Card>
      <CardContent className="space-y-3 pt-6">
        <div className="flex flex-wrap items-center gap-4">
          <div className="min-w-0 flex-1 basis-80">
            <p className="text-sm">
              Let your language model look for terms that mean the same under other names. It sends
              the names, synonyms and descriptions of {count(c.own, "term")} of yours and{" "}
              {count(c.certified, "certified term")} to{" "}
              <span className="break-all font-medium">{c.host}</span> ({c.model}).
            </p>
            <Muted>
              Tables and columns are not named.
              {c.withheld > 0 &&
                ` ${count(c.withheld, "certified term")} not sent, because of personal data or a value from your database.`}
              {c.finished_at &&
                ` Last compared ${new Date(`${c.finished_at}Z`).toLocaleString()}.`}
            </Muted>
          </div>
          <Button
            size="sm"
            disabled={nothing || c.running || compare.isPending}
            onClick={() => compare.mutate(undefined, { onError: failed })}
          >
            {c.running || compare.isPending ? (
              <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />
            ) : (
              <Sparkles className="mr-1.5 h-4 w-4" />
            )}
            {c.running ? `Comparing${c.total ? ` ${c.done} of ${c.total}` : ""}` : "Compare by meaning"}
          </Button>
        </div>
        {nothing && <Muted>There is nothing to compare yet.</Muted>}
        {c.error && <Problem>{c.error}</Problem>}
      </CardContent>
    </Card>
  );
}

function Answered({ id, pairs, merges }: { id: string; pairs: TermPair[]; merges: TermMerge[] }) {
  const answer = useAnswer(id);
  const undo = useTakeApart(id);
  const [asked, setAsked] = useState<TermMerge | null>(null);
  if (pairs.length + merges.length === 0) return <Muted>You have not answered any pair yet.</Muted>;
  const row = "flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-sm";
  return (
    <>
      <div className="divide-y rounded-md border">
        {merges.map((m) => (
          <div key={m.id} className={row}>
            <div className="min-w-0 flex-1 break-words">
              <span className="font-medium">{m.own_label}</span> is part of{" "}
              <span className="font-medium">{m.term.label}</span>
              {!m.can_undo && <Muted>Take the later merge into this term apart first.</Muted>}
            </div>
            <Button size="sm" variant="outline" disabled={!m.can_undo} onClick={() => setAsked(m)}>
              Take apart
            </Button>
          </div>
        ))}
        {pairs.map((p) => (
          <div key={pairKey(p)} className={row}>
            <div className="min-w-0 flex-1 break-words">
              <span className="font-medium">{p.own.label}</span> and{" "}
              <span className="font-medium">{p.certified.label}</span>{" "}
              {p.answer === "related" ? "are different, but related" : "are different"}
              {p.answer === "related" && (
                <Muted>Asking again leaves the relationship between them in the ontology.</Muted>
              )}
            </div>
            <Button
              size="sm"
              variant="outline"
              disabled={answer.isPending}
              onClick={() => answer.mutate({ pairs: [p], answer: "" }, { onError: failed })}
            >
              Ask again
            </Button>
          </div>
        ))}
      </div>
      <Dialog open={!!asked} onOpenChange={(open) => !open && setAsked(null)}>
        {asked && (
          <DialogContent>
            <DialogHeader>
              <DialogTitle>
                Take {asked.own_label} and {asked.term.label} apart?
              </DialogTitle>
              <DialogDescription>
                Both terms come back with their own text and relationships. What you changed since the
                merge stays with {asked.term.label}.
              </DialogDescription>
            </DialogHeader>
            {asked.exported && (
              <p className="break-words text-sm text-amber-700 dark:text-amber-300">
                You exported the merged term. {asked.term.uri} keeps the certified text, for everybody
                who uses it already.
                {asked.not_restored_address && ` ${asked.own_label} gets a new address.`}
              </p>
            )}
            <DialogFooter>
              <Button variant="outline" onClick={() => setAsked(null)}>
                Cancel
              </Button>
              <Button
                disabled={undo.isPending}
                onClick={() =>
                  undo.mutate(asked.id, {
                    onSuccess: (d) => toast.success(`${d.label} is a term of its own again`),
                    onError: failed,
                    onSettled: () => setAsked(null),
                  })
                }
              >
                Take apart
              </Button>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </>
  );
}

function CoverageView({ coverage }: { coverage: Coverage[] }) {
  const { both, databases, here } = coverageGroups(coverage);
  const groups: [string, string, Coverage[]][] = [
    ["In both", "Certified in Auto Ontology, and merged with a term of yours.", both],
    ["Only in the databases", "Certified, with no term of yours merged into it.", databases],
    ["Only here", "No certified term stands for these.", here],
  ];
  return (
    <div className="space-y-6">
      {groups.map(([title, says, terms]) => (
        <section key={title}>
          <h2 className="text-sm font-medium">
            {title} <span className="text-muted-foreground">{terms.length}</span>
          </h2>
          <Muted>{says}</Muted>
          {terms.length > 0 && (
            <div className="mt-2 divide-y rounded-md border">
              {terms.map((t) => (
                <div key={t.uri} className="flex flex-wrap items-baseline gap-x-3 px-4 py-2 text-sm">
                  <span className="font-medium">{t.label}</span>
                  <Badge variant="outline" className="text-[10px]">
                    {TYPE_NAMES[t.node_type]}
                  </Badge>
                  <span className="min-w-0 break-words text-muted-foreground">
                    {t.documents.length > 0
                      ? t.documents.join(", ")
                      : t.where !== "databases" && "No document recorded: added by hand, or from a file"}
                  </span>
                </div>
              ))}
            </div>
          )}
        </section>
      ))}
    </div>
  );
}
