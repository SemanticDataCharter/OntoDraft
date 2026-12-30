import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import { AlertTriangle, ArrowLeft, Download, Loader2, RefreshCw, Upload } from "lucide-react";
import { toast } from "sonner";
import {
  downloadColumnMap,
  useAutoOntology,
  useDecision,
  useHeldTexts,
  useImportRegistry,
} from "@/api/autoOntology";
import { useOntology } from "@/api/ontologies";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  addable,
  firstAnswers,
  givenTwice,
  group,
  KEEP,
  nameOf,
  place,
  toggle,
  waitingForTerm,
  why,
  whyHeld,
  type Group,
} from "@/lib/autoOntology";
import { cn } from "@/lib/utils";
import type { AutoOntologyItem, AutoOntologyMatch, AutoOntologyStatus, HeldText } from "@/types/autoOntology";

const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const failed = (error: Error) => toast.error(error.message);

const STATE_HERE: Partial<Record<AutoOntologyItem["state"], [string, string]>> = {
  in: ["Same as certified", "bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-200"],
  changed: ["Changed there", "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-200"],
  held: ["Changed there, to check", "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-200"],
  uncertified: ["No longer certified", "bg-gray-100 text-gray-700 dark:bg-gray-800 dark:text-gray-300"],
  missing: ["No longer there", "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200"],
  detached: ["Yours to edit", "bg-gray-100 text-gray-700 dark:bg-gray-800 dark:text-gray-300"],
};

export default function AutoOntology() {
  const { id = "" } = useParams<{ id: string }>();
  const { data: ontology } = useOntology(id);
  const { data: status, error } = useAutoOntology(id);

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
        <h1 className="mt-2 text-2xl font-bold tracking-tight">Terms from Auto Ontology</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Bring in what your people certified there. You decide what comes in and what changes.
        </p>
      </div>
      {error && <Notice tone="error">{error.message}</Notice>}
      {!status && !error && <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />}
      {status && <Reading id={id} status={status} />}
      {status && status.items.length > 0 && (
        <Decisions key={status.read_at} id={id} status={status} />
      )}
      {status && <Files id={id} name={ontology?.name ?? "ontology"} status={status} />}
    </div>
  );
}

function Notice({ tone = "info", children }: { tone?: "info" | "error"; children: ReactNode }) {
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cn(
        "flex items-start gap-3 rounded-md border px-4 py-3 text-sm",
        tone === "error" ? "bg-red-50 dark:bg-red-950" : "bg-muted",
      )}
    >
      {tone === "error" && <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />}
      <div className="min-w-0 break-words">{children}</div>
    </div>
  );
}

function Reading({ id, status }: { id: string; status: AutoOntologyStatus }) {
  const read = useDecision<{ version: string }>(id, "read");
  const [version, setVersion] = useState(status.stated_version);

  if (status.problem) return <Notice tone="error">{status.problem}</Notice>;
  const percent = status.read_total ? Math.round((100 * status.read_done) / status.read_total) : 0;
  return (
    <Card>
      <CardContent className="space-y-4 pt-6">
        <div className="flex flex-wrap items-end gap-4">
          <div className="mr-auto min-w-0">
            <p className="break-all text-sm font-medium">{status.deployment}</p>
            <p className="text-sm text-muted-foreground">
              {status.read_at
                ? `Last read ${new Date(`${status.read_at}Z`).toLocaleString()}`
                : "Not read yet"}
            </p>
          </div>
          <div>
            <Label htmlFor="aoVersion" className="text-xs text-muted-foreground">
              Its version, for your records
            </Label>
            <Input
              id="aoVersion"
              value={version}
              maxLength={64}
              placeholder="1.5.0"
              onChange={(e) => setVersion(e.target.value)}
              className="mt-1 h-9 w-40"
            />
          </div>
          <Button
            size="sm"
            disabled={status.reading || read.isPending}
            onClick={() => read.mutate({ version }, { onError: failed })}
          >
            {status.reading ? (
              <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />
            ) : (
              <RefreshCw className="mr-1.5 h-4 w-4" />
            )}
            {status.reading ? "Reading" : status.read_at ? "Read again" : "Read"}
          </Button>
        </div>
        {status.reading && (
          <div>
            <div
              role="progressbar"
              aria-label="Reading Auto Ontology"
              aria-valuenow={percent}
              className="h-2 overflow-hidden rounded-full bg-muted"
            >
              <div className="h-full bg-primary transition-all" style={{ width: `${percent}%` }} />
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              {status.read_total
                ? `${status.read_done} of ${count(status.read_total, "term")}`
                : "Starting"}
            </p>
          </div>
        )}
        {status.error && <Notice tone="error">{status.error}</Notice>}
        {status.warnings.map((warning) => (
          <Notice key={warning}>{warning}</Notice>
        ))}
      </CardContent>
    </Card>
  );
}

function Decisions({ id, status }: { id: string; status: AutoOntologyStatus }) {
  const { items } = status;
  const matches = status.matches.filter((m) => !m.detached || m.new_id);
  const toAdd = addable(items);
  const held = group(items, (i) => i.state === "held");
  const changed = items.filter((i) => i.state === "changed");
  const here = group(items, (i) => i.label_here !== "");
  const waiting = waitingForTerm(items);
  const blocked = items.filter((i) => i.state === "blocked");
  const size = (groups: Group[]) =>
    groups.reduce((n, g) => n + g.columns.length + (g.termIncluded ? 1 : 0), 0);

  const lists: [string, string, number, ReactNode][] = [
    ["matches", "Replaced", matches.length, <Matches key="m" id={id} status={status} />],
    ["changed", "Changed", changed.length, <Changed key="c" id={id} items={changed} />],
    ["add", "To add", size(toAdd), <ToAdd key="a" id={id} groups={toAdd} waiting={status.waiting} />],
    ["held", "To check", size(held), <Held key="h" id={id} groups={held} />],
    ["here", "In this ontology", size(here), <Here key="i" groups={here} />],
    [
      "blocked",
      "Not ready",
      blocked.length + waiting.length,
      <NotReady key="n" blocked={blocked} waiting={waiting} />,
    ],
  ];
  const shown = lists.filter(([, , n]) => n > 0);
  const [chosen, setChosen] = useState("");
  // Stay on a list until it is empty, then go to the first that needs an answer.
  // A new reading starts over.
  const current = shown.some(([name]) => name === chosen) ? chosen : (shown[0]?.[0] ?? "");
  if (current !== chosen) setChosen(current);

  return (
    <Tabs value={current} onValueChange={setChosen}>
      <TabsList className="h-auto flex-wrap justify-start">
        {shown.map(([name, title, n]) => (
          <TabsTrigger key={name} value={name}>
            {title}
            <span className="ml-1.5 text-xs text-muted-foreground">{n}</span>
          </TabsTrigger>
        ))}
      </TabsList>
      {shown.map(([name, , , content]) => (
        <TabsContent key={name} value={name} className="mt-4">
          {content}
        </TabsContent>
      ))}
    </Tabs>
  );
}

/** Two checkboxes share a row width, so that a term and its columns line up. */
function Row({
  item,
  indent,
  checked,
  onToggle,
  children,
}: {
  item: AutoOntologyItem;
  indent?: boolean;
  checked?: boolean;
  onToggle?: () => void;
  children?: ReactNode;
}) {
  const content = (
    <div className="min-w-0 flex-1">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className={cn("text-sm", !indent && "font-medium")}>{nameOf(item)}</span>
        <span className="break-all font-mono text-xs text-muted-foreground">{place(item)}</span>
      </div>
      {children}
    </div>
  );
  const className = cn("flex items-start gap-3 px-4 py-2.5", indent && "pl-10");
  if (!onToggle) return <div className={className}>{content}</div>;
  return (
    <label className={cn(className, "cursor-pointer hover:bg-muted/50")}>
      <input
        type="checkbox"
        checked={checked}
        onChange={onToggle}
        className="mt-0.5 h-4 w-4 shrink-0 rounded border-input"
      />
      {content}
    </label>
  );
}

function Groups({
  groups,
  selected,
  onToggle,
  children,
}: {
  groups: Group[];
  selected?: Set<string>;
  onToggle?: (item: AutoOntologyItem) => void;
  children?: (item: AutoOntologyItem) => ReactNode;
}) {
  const row = (item: AutoOntologyItem, indent: boolean) => (
    <Row
      key={item.id}
      item={item}
      indent={indent}
      checked={selected?.has(item.id)}
      onToggle={onToggle && (() => onToggle(item))}
    >
      {children?.(item)}
    </Row>
  );
  return (
    <div className="divide-y rounded-md border">
      {groups.map(({ term, termIncluded, columns }) => (
        <div key={term.id}>
          {termIncluded ? row(term, false) : <Row item={term} />}
          {columns.map((column) => row(column, true))}
        </div>
      ))}
    </div>
  );
}

function Actions({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap items-center gap-3 pb-4">{children}</div>;
}

const Muted = ({ children }: { children: ReactNode }) => (
  <p className="break-words text-sm text-muted-foreground">{children}</p>
);

function ToAdd({ id, groups, waiting }: { id: string; groups: Group[]; waiting: number }) {
  const add = useDecision<{ ids: string[] }>(id, "add");
  const all = groups.flatMap((g) => [...(g.termIncluded ? [g.term.id] : []), ...g.columns.map((c) => c.id)]);
  const [picked, setSelected] = useState<Set<string>>(new Set());
  const selected = new Set(all.filter((i) => picked.has(i)));

  return (
    <>
      {waiting > 0 && (
        <div className="pb-4">
          <Notice>
            {count(waiting, "term")} from here {waiting === 1 ? "is" : "are"} no longer in Auto
            Ontology. Answer the list &ldquo;Replaced&rdquo; first: otherwise the same column could
            get a second address.
          </Notice>
        </div>
      )}
      <Actions>
        <Button
          size="sm"
          disabled={selected.size === 0 || waiting > 0 || add.isPending}
          onClick={() =>
            add.mutate(
              { ids: [...selected] },
              { onSuccess: (d) => toast.success(`Added ${count(d.count, "term")}`), onError: failed },
            )
          }
        >
          {add.isPending && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
          Add {selected.size || ""}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setSelected(selected.size === all.length ? new Set() : new Set(all))}
        >
          {selected.size === all.length ? "Select none" : "Select all"}
        </Button>
        <Muted>A column comes in as a term of its own, related to the term of its table.</Muted>
      </Actions>
      <Groups groups={groups} selected={selected} onToggle={(i) => setSelected(toggle(selected, i, groups))}>
        {(item) => (
          <>
            <Muted>{item.definition}</Muted>
            {item.uri && <Muted>It keeps its address {item.uri}</Muted>}
            {item.same_name.length > 0 && (
              <p className="text-xs text-amber-700 dark:text-amber-300">
                A term with this name is already here. This one gets an address of its own.
              </p>
            )}
          </>
        )}
      </Groups>
    </>
  );
}

function Held({ id, groups }: { id: string; groups: Group[] }) {
  const texts = useHeldTexts(id);
  const confirm = useDecision<{ items: Record<string, string> }>(id, "confirm");
  const [shown, setShown] = useState<Map<string, HeldText>>(new Map());
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const ids = groups.flatMap((g) => [...(g.termIncluded ? [g.term.id] : []), ...g.columns.map((c) => c.id)]);
  const seen = ids.filter((i) => shown.has(i));
  const chosen = seen.filter((i) => picked.has(i));

  return (
    <>
      <Actions>
        {seen.length < ids.length ? (
          <Button
            size="sm"
            disabled={texts.isPending}
            onClick={() =>
              texts.mutate(ids, {
                onSuccess: (found) => setShown(new Map(found.map((t) => [t.id, t]))),
                onError: failed,
              })
            }
          >
            {texts.isPending && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
            Show the texts
          </Button>
        ) : (
          <Button
            size="sm"
            disabled={chosen.length === 0 || confirm.isPending}
            onClick={() =>
              confirm.mutate(
                { items: Object.fromEntries(chosen.map((i) => [i, shown.get(i)!.review_hash])) },
                {
                  onSuccess: (d) => {
                    setPicked(new Set());
                    toast.success(`Confirmed ${count(d.count, "text")}`);
                  },
                  onError: (error) => {
                    setShown(new Map());
                    failed(error);
                  },
                },
              )
            }
          >
            {confirm.isPending && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
            These may come in {chosen.length ? `(${chosen.length})` : ""}
          </Button>
        )}
        <div className="min-w-0 flex-1 basis-80">
          <Muted>
            Read each name and definition. Confirm it only if nothing in it is private: it will be
            in every export. OntoDraft does not keep these texts until you confirm them.
          </Muted>
        </div>
      </Actions>
      <Groups
        groups={groups}
        selected={new Set(chosen)}
        onToggle={
          seen.length === ids.length
            ? (item) => {
                const next = new Set(chosen);
                if (!next.delete(item.id)) next.add(item.id);
                setPicked(next);
              }
            : undefined
        }
      >
        {(item) => {
          const text = shown.get(item.id);
          return (
            <>
              <p className="text-xs text-amber-700 dark:text-amber-300">{whyHeld(item)}</p>
              {text && (
                <div className="mt-1 text-sm">
                  {text.name !== item.name && <p className="font-medium">{text.name}</p>}
                  <p>{text.definition}</p>
                  {text.synonyms.length > 0 && <p>Synonyms: {text.synonyms.join(", ")}</p>}
                </div>
              )}
            </>
          );
        }}
      </Groups>
    </>
  );
}

function Changed({ id, items }: { id: string; items: AutoOntologyItem[] }) {
  const accept = useDecision<{ items: Record<string, string> }>(id, "accept");
  const send = (chosen: AutoOntologyItem[]) =>
    accept.mutate(
      { items: Object.fromEntries(chosen.map((i) => [i.id, i.text_hash])) },
      { onSuccess: (d) => toast.success(`Updated ${count(d.count, "term")}`), onError: failed },
    );
  return (
    <>
      <Actions>
        <Button size="sm" disabled={accept.isPending} onClick={() => send(items)}>
          Accept all {items.length > 1 ? items.length : ""}
        </Button>
        <Muted>The address, synonyms and relationships stay.</Muted>
      </Actions>
      <div className="divide-y rounded-md border">
        {items.map((item) => (
          <div key={item.id} className="space-y-2 px-4 py-3">
            <div className="flex items-start justify-between gap-3">
              <p className="break-all font-mono text-xs text-muted-foreground">{place(item)}</p>
              <Button size="sm" variant="outline" disabled={accept.isPending} onClick={() => send([item])}>
                Accept
              </Button>
            </div>
            <div className="grid gap-4 text-sm sm:grid-cols-2">
              {[
                ["Here now", item.label_here, item.definition_here],
                ["Certified in Auto Ontology", item.name, item.definition],
              ].map(([title, name, definition]) => (
                <div key={title} className="min-w-0 break-words">
                  <p className="text-xs text-muted-foreground">{title}</p>
                  <p className="font-medium">{name}</p>
                  <p>{definition || "No definition"}</p>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </>
  );
}

function Matches({ id, status }: { id: string; status: AutoOntologyStatus }) {
  const match = useDecision<{ replaced_by: Record<string, string>; keep: string[] }>(id, "match");
  const { items, matches } = status;
  const byId = useMemo(() => new Map(items.map((i) => [i.id, i])), [items]);
  const at = (m: AutoOntologyMatch) => place(byId.get(m.old_id)!);
  const rows = matches
    .filter((m) => !m.detached || m.new_id)
    .sort((a, b) => at(a).localeCompare(at(b)));
  const [given, setGiven] = useState<Record<string, string>>({});
  // A new reading brings new items: answers for others no longer count.
  const answers = { ...firstAnswers(rows) };
  for (const [old, answer] of Object.entries(given)) {
    if (old in answers && (!answer || answer === KEEP || byId.has(answer))) answers[old] = answer;
  }
  const twice = givenTwice(answers);
  const answered = Object.entries(answers).filter(([, a]) => a);
  const free = items.filter((i) => !i.uri).sort((a, b) => place(a).localeCompare(place(b)));

  return (
    <>
      <Actions>
        <Button
          size="sm"
          disabled={answered.length === 0 || twice.size > 0 || match.isPending}
          onClick={() =>
            match.mutate(
              {
                replaced_by: Object.fromEntries(answered.filter(([, a]) => a !== KEEP)),
                keep: answered.filter(([, a]) => a === KEEP).map(([old]) => old),
              },
              {
                onSuccess: (d) => {
                  setGiven({});
                  toast.success(`Saved ${count(d.count, "answer")}`);
                },
                onError: failed,
              },
            )
          }
        >
          {match.isPending && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
          Confirm {answered.length || ""}
        </Button>
        <div className="min-w-0 flex-1 basis-80">
          <Muted>
            These terms are here, and Auto Ontology no longer has them. That happens when a source
            is reset. Say which term replaced each: it then keeps its address and the text you have.
            Matches on the same column are filled in. Check them.
          </Muted>
        </div>
      </Actions>
      <div className="divide-y rounded-md border">
        {rows.map((m) => {
          const old = byId.get(m.old_id)!;
          const suggested = m.new_id ? byId.get(m.new_id) : undefined;
          return (
            <div key={m.old_id} className="grid items-center gap-2 px-4 py-2.5 sm:grid-cols-2">
              <div className="min-w-0">
                <p className="text-sm font-medium">{old.label_here || nameOf(old) || old.uri}</p>
                <p className="break-all font-mono text-xs text-muted-foreground">{place(old)}</p>
              </div>
              <div className="min-w-0">
                <select
                  aria-label={`What replaced ${old.label_here || old.uri}`}
                  value={answers[m.old_id]}
                  onChange={(e) => setGiven({ ...given, [m.old_id]: e.target.value })}
                  className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
                >
                  <option value="">No answer yet</option>
                  <option value={KEEP}>Nothing. Keep it as our own term</option>
                  {free
                    .filter((i) => i.kind === old.kind)
                    .map((i) => (
                      <option key={i.id} value={i.id}>
                        {place(i)}: {nameOf(i)}
                      </option>
                    ))}
                </select>
                {twice.has(answers[m.old_id]) && (
                  <p className="text-xs text-destructive">This one is chosen twice.</p>
                )}
                {!m.by_column && suggested && (
                  <p className="text-xs text-muted-foreground">
                    Perhaps {nameOf(suggested)}: it has the same table.
                  </p>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </>
  );
}

function Here({ groups }: { groups: Group[] }) {
  return (
    <Groups groups={groups}>
      {(item) => {
        const [text, style] = STATE_HERE[item.state] ?? [item.state, ""];
        return (
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <Badge variant="secondary" className={style}>
              {text}
            </Badge>
            <span className="break-all font-mono text-xs text-muted-foreground">{item.uri}</span>
          </div>
        );
      }}
    </Groups>
  );
}

function NotReady({ blocked, waiting }: { blocked: AutoOntologyItem[]; waiting: AutoOntologyItem[] }) {
  return (
    <>
      <Actions>
        <Muted>Put these right in Auto Ontology, and read it again.</Muted>
      </Actions>
      <div className="divide-y rounded-md border">
        {[...blocked, ...waiting].map((item) => (
          <Row key={item.id} item={item}>
            <Muted>{why(item) || "Comes in only with the term of its table, which is not ready"}</Muted>
          </Row>
        ))}
      </div>
    </>
  );
}

function Files({ id, name, status }: { id: string; name: string; status: AutoOntologyStatus }) {
  const registry = useImportRegistry(id);
  const input = useRef<HTMLInputElement>(null);
  const [leftOut, setLeftOut] = useState<string[]>([]);
  useEffect(() => setLeftOut([]), [id]);

  return (
    <div className="grid gap-4 md:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Column map</CardTitle>
          <CardDescription>
            Says which term each column of your databases means. Private: it names your tables and
            columns. The ontology does not.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-2">
          <Button
            size="sm"
            variant="outline"
            disabled={status.map_columns === 0}
            onClick={() => downloadColumnMap(id, name).catch(failed)}
          >
            <Download className="mr-1.5 h-4 w-4" />
            Download {status.map_columns ? count(status.map_columns, "column") : ""}
          </Button>
          {status.map_not_exported > 0 && (
            <Muted>
              {count(status.map_not_exported, "column")} not in it: export the ontology first, which
              makes the addresses permanent.
            </Muted>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Addresses from SDC_Agents</CardTitle>
          <CardDescription>
            If you made a vocabulary with SDC_Agents, its terms keep their addresses here. Choose
            its file .sdc-cache/vocabulary/registry.json before you add terms.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-2">
          <input
            ref={input}
            type="file"
            accept=".json,application/json"
            aria-label="SDC_Agents registry"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (!file) return;
              registry.mutate(file, {
                onSuccess: (d) => {
                  setLeftOut(d.left_out);
                  toast.success(`Kept ${count(d.addresses, "address", "addresses")}`);
                },
                onError: failed,
              });
            }}
          />
          <Button
            size="sm"
            variant="outline"
            disabled={registry.isPending}
            onClick={() => input.current?.click()}
          >
            <Upload className="mr-1.5 h-4 w-4" />
            Choose the file
          </Button>
          {leftOut.map((line) => (
            <Muted key={line}>Left out: {line}</Muted>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}
