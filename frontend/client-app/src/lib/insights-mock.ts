// Temporary PAR-54 mock until the document-service insights endpoint lands.
// To remove: delete this file plus the mockWritingInsights import, USE_INSIGHTS_MOCK const
// and its `if` line in insightsApi.get (src/lib/api.ts).
import type { InsightsRange, WritingInsights } from "@/types";

export async function mockWritingInsights(days: InsightsRange): Promise<WritingInsights> {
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
  const versions = activity.reduce((sum, p) => sum + p.edits, 0);
  return {
    totals: { documents: 12, words: 8431, versions, avgWordsPerDoc: 702 },
    activity,
    wordBuckets: [
      { label: "0-100", count: 2 },
      { label: "101-500", count: 5 },
      { label: "501-1000", count: 3 },
      { label: "1000+", count: 2 },
    ],
    topDocuments: [
      { id: "11111111-1111-4111-8111-111111111111", title: "Q4 plan", versions: 9, wordCount: 1204, updatedAt: today.toISOString() },
      { id: "22222222-2222-4222-8222-222222222222", title: "Otter onboarding guide", versions: 7, wordCount: 860, updatedAt: today.toISOString() },
      { id: "33333333-3333-4333-8333-333333333333", title: "Retro notes", versions: 4, wordCount: 312, updatedAt: today.toISOString() },
    ],
  };
}
