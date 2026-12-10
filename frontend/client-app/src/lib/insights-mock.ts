// PAR-54 TEMPORARY MOCK — parent removes at integration
// Typed stand-in for GET /api/v1/documents/insights until the backend lands.
// Delete this file and the USE_INSIGHTS_MOCK switch in src/lib/api.ts.
import type { WritingInsights } from "@/types";

export async function buildInsightsMock(days: number): Promise<WritingInsights> {
  await new Promise((resolve) => setTimeout(resolve, 300));
  const today = new Date();
  const activity = Array.from({ length: days }, (_, i) => {
    const d = new Date(today);
    d.setUTCDate(d.getUTCDate() - (days - 1 - i));
    return {
      date: d.toISOString().slice(0, 10),
      edits: (i * 7) % 5,
      created: i % 6 === 0 ? 1 : 0,
    };
  });
  return {
    totals: { documents: 12, words: 8431, versions: 57, avgWordsPerDoc: 702 },
    activity,
    wordBuckets: [
      { label: "0-100", count: 2 },
      { label: "101-500", count: 5 },
      { label: "501-1000", count: 3 },
      { label: "1000+", count: 2 },
    ],
    topDocuments: [
      { id: "mock-1", title: "Q4 plan", versions: 9, wordCount: 1204, updatedAt: today.toISOString() },
      { id: "mock-2", title: "Launch checklist", versions: 7, wordCount: 640, updatedAt: today.toISOString() },
      { id: "mock-3", title: "Team retro notes", versions: 6, wordCount: 410, updatedAt: today.toISOString() },
      { id: "mock-4", title: "Hiring rubric", versions: 4, wordCount: 980, updatedAt: today.toISOString() },
      { id: "mock-5", title: "Roadmap draft", versions: 3, wordCount: 1530, updatedAt: today.toISOString() },
    ],
  };
}
