import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient from "@/api/client";
import { keys } from "@/api/ontologies";
import type { AutoOntologyStatus, HeldText } from "@/types/autoOntology";

const key = (id: string) => ["ontologies", id, "auto-ontology"] as const;

export function useAutoOntology(ontologyId: string) {
  return useQuery<AutoOntologyStatus>({
    queryKey: key(ontologyId),
    queryFn: async () => (await apiClient.get(`/ontologies/${ontologyId}/auto-ontology`)).data,
    enabled: !!ontologyId,
    staleTime: 0, // An export, a delete or an undo in the editor changes it.
    refetchInterval: (query) => (query.state.data?.reading ? 1500 : false),
  });
}

/** Send a decision, then load the list and the graph again, also when it was refused. */
export function useDecision<Body>(ontologyId: string, what: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: Body) =>
      (await apiClient.post<{ count: number }>(`/ontologies/${ontologyId}/auto-ontology/${what}`, body)).data,
    onSettled: async () => {
      await qc.invalidateQueries({ queryKey: key(ontologyId) });
      void qc.invalidateQueries({ queryKey: keys.graph(ontologyId) });
      void qc.invalidateQueries({ queryKey: keys.detail(ontologyId), exact: true });
    },
  });
}

/** Texts that are not kept. They come straight from Auto Ontology and are shown once. */
export function useHeldTexts(ontologyId: string) {
  return useMutation({
    mutationFn: async (ids: string[]) =>
      (await apiClient.post<HeldText[]>(`/ontologies/${ontologyId}/auto-ontology/texts`, { ids })).data,
    gcTime: 0,
  });
}

export function useImportRegistry(ontologyId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (file: File) => {
      const form = new FormData();
      form.append("file", file);
      const { data } = await apiClient.post<{
        addresses: number;
        deprecated: number;
        left_out: string[];
      }>(`/ontologies/${ontologyId}/auto-ontology/registry`, form, {
        headers: { "Content-Type": "multipart/form-data" },
      });
      return data;
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: key(ontologyId) }),
  });
}

export async function downloadColumnMap(ontologyId: string, name: string): Promise<void> {
  const { data } = await apiClient.get<Blob>(`/ontologies/${ontologyId}/auto-ontology/column-map`, {
    responseType: "blob",
  });
  const url = URL.createObjectURL(data);
  const link = document.createElement("a");
  link.href = url;
  link.download = `PRIVATE ${name} column map.csv`;
  link.click();
  URL.revokeObjectURL(url);
}
