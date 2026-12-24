"use client";

import { Search } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { kb, type SearchHit } from "@/lib/api";

export function SearchPanel() {
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [busy, setBusy] = useState(false);

  async function search() {
    if (!query.trim()) return;
    setBusy(true);
    try {
      setHits((await kb.search(query)).reranked);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="gap-4">
      <CardHeader>
        <CardTitle className="text-sm">Which passages would a question use?</CardTitle>
        <CardDescription>Runs the same search the agent uses, without asking the AI for an answer.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void search(); }}>
          <Input placeholder="e.g. senior citizen FD rate for 13 months" value={query} onChange={(e) => setQuery(e.target.value)} />
          <Button type="submit" disabled={busy || !query.trim()}><Search /> {busy ? "Searching…" : "Search"}</Button>
        </form>
        {hits && (
          <>
            <div className="flex items-center text-xs text-muted-foreground">
              <span className="mr-auto">The top 5 above the relevance threshold are what the AI answers from.</span>
              <Button size="sm" variant="link" className="h-auto p-0 text-xs" onClick={() => setHits(null)}>Clear</Button>
            </div>
            <div className="max-h-[26rem] space-y-2 overflow-y-auto pr-1">
              {hits.slice(0, 8).map((h, i) => (
                <div key={h.chunk_id} className="rounded-md border p-2.5 text-xs">
                  <p className="mb-1 flex flex-wrap gap-x-2 text-muted-foreground">
                    <span className="font-medium text-foreground">#{i + 1}</span>
                    <span>relevance {h.rerank_score?.toFixed(2)}</span>
                    <span>vector #{h.dense_rank ?? "-"}</span>
                    <span>keyword #{h.keyword_rank ?? "-"}</span>
                  </p>
                  <p className="mb-1 text-muted-foreground">{h.section}</p>
                  <p className="whitespace-pre-wrap">{h.text.slice(0, 500)}{h.text.length > 500 && "…"}</p>
                </div>
              ))}
              {hits.length === 0 && <p className="text-xs text-muted-foreground">No passages found.</p>}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}
