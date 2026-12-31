import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient from "@/api/client";
import { keys } from "@/api/ontologies";
import type { MatchingStatus, MergePreview, TermPair } from "@/types/matching";

const key = (id: string) => ["ontologies", id, "matching"] as const;
const address = (id: string) => `/ontologies/${id}/matching`;
const uris = (pairs: TermPair[]) =>
  pairs.map((p) => ({ own: p.own.uri, certified: p.certified.uri }));

export function useMatching(ontologyId: string) {
  return useQuery<MatchingStatus>({
    queryKey: key(ontologyId),
    queryFn: async () => (await apiClient.get(address(ontologyId))).data,
    enabled: !!ontologyId,
    staleTime: 0, // The editor and new documents change it.
    refetchInterval: (query) => (query.state.data?.comparison.running ? 1500 : false),
  });
}

/** What merging would do. It changes nothing. */
export function usePreview(ontologyId: string) {
  return useMutation({
    mutationFn: async (pairs: TermPair[]) =>
      (await apiClient.post<MergePreview[]>(`${address(ontologyId)}/preview`, { pairs: uris(pairs) })).data,
    gcTime: 0,
  });
}

/** Send an answer, then load everything again, also when it was refused. */
function useChange<Body, Answer>(ontologyId: string, send: (body: Body) => [string, unknown]) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: Body) => {
      const [path, content] = send(body);
      return (await apiClient.post<Answer>(`${address(ontologyId)}/${path}`, content)).data;
    },
    onSettled: async () => {
      await qc.invalidateQueries({ queryKey: key(ontologyId) });
      void qc.invalidateQueries({ queryKey: keys.graph(ontologyId) });
      void qc.invalidateQueries({ queryKey: keys.detail(ontologyId), exact: true });
    },
  });
}

export const useMerge = (id: string) =>
  useChange<MergePreview[], { count: number }>(id, (seen) => [
    "merge",
    { pairs: seen.map(({ own, certified, hash }) => ({ own, certified, hash })) },
  ]);

export const useAnswer = (id: string) =>
  useChange<{ pairs: TermPair[]; answer: TermPair["answer"] }, { count: number }>(
    id,
    ({ pairs, answer }) => ["answer", { pairs: uris(pairs), answer }],
  );

export const useTakeApart = (id: string) =>
  useChange<string, { uri: string; label: string }>(id, (merge) => [`merges/${merge}/undo`, {}]);

export const useCompare = (id: string) =>
  useChange<void, { count: number }>(id, () => ["compare", {}]);
