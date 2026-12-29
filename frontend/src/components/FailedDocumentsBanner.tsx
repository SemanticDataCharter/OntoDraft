import { AlertTriangle } from "lucide-react";
import { toast } from "sonner";
import { useDocuments, useProcessOntology } from "@/api/ontologies";
import { Button } from "@/components/ui/button";
import type { Ontology } from "@/types/ontology";

interface FailedDocumentsBannerProps {
  ontologyId: string;
  status: Ontology["status"];
}

/** Says which documents failed and why, and offers to try them again. */
export default function FailedDocumentsBanner({ ontologyId, status }: FailedDocumentsBannerProps) {
  const { data: documents } = useDocuments(ontologyId, status);
  const process = useProcessOntology(ontologyId);
  const failed = documents?.filter((d) => d.status === "error") ?? [];

  if (status === "processing" || failed.length === 0) return null;

  return (
    <div role="alert" className="flex items-start gap-3 border-b bg-red-50 dark:bg-red-950 px-4 py-3 text-sm">
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
      <div className="max-h-32 flex-1 overflow-y-auto">
        <p className="font-medium">
          {failed.length === 1 ? "A document was" : `${failed.length} documents were`} not
          processed. Nothing from {failed.length === 1 ? "it" : "them"} is in the ontology.
        </p>
        <ul>
          {failed.map((d) => (
            <li key={d.id} className="break-words">
              {d.filename}: {d.error_message}
            </li>
          ))}
        </ul>
      </div>
      <Button
        size="sm"
        variant="outline"
        disabled={process.isPending}
        onClick={() => process.mutate(undefined, { onError: (e) => toast.error(e.message) })}
      >
        Try again
      </Button>
    </div>
  );
}
