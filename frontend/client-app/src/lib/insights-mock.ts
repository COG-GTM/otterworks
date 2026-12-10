// PAR-54 TEMPORARY MOCK — delete this file once document-service serves
// GET /api/v1/documents/insights (see the switch at `insightsApi` in ./api.ts).
import type { WritingInsights } from "@/types";

const TOP_DOCUMENTS = [
  { title: "Q4 plan", versions: 9, wordCount: 1204 },
  { title: "Onboarding guide", versions: 7, wordCount: 2310 },
  { title: "Design review notes", versions: 6, wordCount: 640 },
  { title: "Release checklist", versions: 4, wordCount: 315 },
  { title: "Team retro", versions: 3, wordCount: 88 },
];

export const mockInsightsApi = {
  get: async (days = 30): Promise<WritingInsights> => {
    await new Promise((resolve) => setTimeout(resolve, 400));
    const today = new Date();
    const activity = Array.from({ length: days }, (_, i) => {
      const d = new Date(today);
      d.setUTCDate(d.getUTCDate() - (days - 1 - i));
      return {
        date: d.toISOString().slice(0, 10),
        edits: (i * 7 + 3) % 6,
        created: i % 5 === 0 ? 1 : 0,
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
      topDocuments: TOP_DOCUMENTS.map((doc, i) => ({
        id: `00000000-0000-4000-8000-00000000000${i + 1}`,
        ...doc,
        updatedAt: new Date(today.getTime() - i * 86_400_000).toISOString(),
      })),
    };
  },
};
