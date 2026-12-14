import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { format, parseISO } from "date-fns";
import { FileText, GitCommitHorizontal, Gauge, PenLine, Type } from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AppShell } from "@/components/layout/app-shell";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorBoundary } from "@/components/ui/error-boundary";
import { insightsApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { InsightsRange } from "@/types";

const RANGES: InsightsRange[] = [7, 30, 90];

export default function InsightsPage() {
  return (
    <AppShell>
      <ErrorBoundary>
        <InsightsContent />
      </ErrorBoundary>
    </AppShell>
  );
}

function InsightsContent() {
  const [days, setDays] = useState<InsightsRange>(30);
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["documents", "insights", days],
    queryFn: () => insightsApi.get(days),
    staleTime: 0,
  });

  return (
    <div className="max-w-7xl mx-auto space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Writing Insights</h1>
          <p className="text-sm text-gray-500 mt-1">
            Activity over the last {days} days. Totals, word lengths and most revised documents are all-time.
          </p>
        </div>
        <div
          role="group"
          aria-label="Date range"
          className="inline-flex rounded-lg border border-gray-300 bg-white p-0.5"
        >
          {RANGES.map((r) => (
            <button
              key={r}
              onClick={() => setDays(r)}
              aria-pressed={days === r}
              data-testid={`range-${r}`}
              className={cn(
                "px-3 py-1.5 text-sm font-medium rounded-md transition",
                days === r ? "bg-otter-600 text-white" : "text-gray-600 hover:bg-gray-100",
              )}
            >
              {r} days
            </button>
          ))}
        </div>
      </div>

      {isLoading && <InsightsSkeleton />}

      {!isLoading && (isError || !data) && (
        <div className="bg-white border border-gray-200 rounded-xl p-10 text-center" data-testid="insights-error">
          <h2 className="text-lg font-semibold text-gray-900">Insights are unavailable</h2>
          <p className="text-sm text-gray-500 mt-2">
            We couldn&apos;t load your writing insights. Please try again.
          </p>
          <button
            onClick={() => refetch()}
            className="mt-4 px-4 py-2 bg-otter-600 text-white rounded-lg hover:bg-otter-700 transition text-sm font-medium"
          >
            Retry
          </button>
        </div>
      )}

      {data && data.totals.documents === 0 && (
        <div className="bg-white border border-gray-200 rounded-xl" data-testid="insights-empty">
          <EmptyState
            icon={PenLine}
            title="No writing insights yet"
            description="Create your first document and your writing activity will show up here."
          />
          <div className="pb-8 text-center">
            <Link to="/documents" className="text-sm font-medium text-otter-600 hover:underline">
              Go to Documents
            </Link>
          </div>
        </div>
      )}

      {data && data.totals.documents > 0 && (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <KpiTile icon={FileText} label="Documents" value={data.totals.documents} color="blue" />
            <KpiTile icon={Type} label="Words" value={data.totals.words} color="green" />
            <KpiTile icon={GitCommitHorizontal} label="Versions" value={data.totals.versions} color="purple" />
            <KpiTile icon={Gauge} label="Avg words / doc" value={data.totals.avgWordsPerDoc} color="orange" />
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="lg:col-span-2 bg-white rounded-xl border border-gray-200 p-5" data-testid="activity-chart">
              <h2 className="text-sm font-semibold text-gray-700 mb-3">Activity ({days}d)</h2>
              <div className="h-64">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={data.activity} margin={{ top: 5, right: 10, left: 0, bottom: 5 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
                    <XAxis
                      dataKey="date"
                      tick={{ fontSize: 11 }}
                      minTickGap={24}
                      tickFormatter={(d: string) => format(parseISO(d), "MMM d")}
                    />
                    <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                    <Tooltip labelFormatter={(d) => format(parseISO(String(d)), "PP")} />
                    <Legend />
                    <Area type="monotone" dataKey="edits" name="Edits" stroke="#2563eb" fill="#bfdbfe" />
                    <Area type="monotone" dataKey="created" name="Created" stroke="#16a34a" fill="#bbf7d0" />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            </div>
            <div className="bg-white rounded-xl border border-gray-200 p-5" data-testid="word-buckets-chart">
              <h2 className="text-sm font-semibold text-gray-700 mb-3">Document length (words)</h2>
              <div className="h-64">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={data.wordBuckets} margin={{ top: 5, right: 10, left: 0, bottom: 5 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
                    <XAxis dataKey="label" tick={{ fontSize: 11 }} />
                    <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                    <Tooltip />
                    <Bar dataKey="count" name="Documents" fill="#7c3aed" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>

          <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
            <h2 className="text-sm font-semibold text-gray-700 px-5 pt-5 pb-3">Most revised documents</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-sm" data-testid="top-documents">
                <thead className="bg-gray-50 text-left text-gray-500">
                  <tr>
                    <th className="px-5 py-2.5 font-medium">Title</th>
                    <th className="px-5 py-2.5 font-medium text-right">Versions</th>
                    <th className="px-5 py-2.5 font-medium text-right">Words</th>
                    <th className="px-5 py-2.5 font-medium text-right">Last updated</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {data.topDocuments.map((doc) => (
                    <tr key={doc.id} className="hover:bg-gray-50">
                      <td className="px-5 py-2.5">
                        <Link to={`/documents/${doc.id}`} className="font-medium text-otter-600 hover:underline">
                          {doc.title || "Untitled"}
                        </Link>
                      </td>
                      <td className="px-5 py-2.5 text-right tabular-nums">{doc.versions}</td>
                      <td className="px-5 py-2.5 text-right tabular-nums">{doc.wordCount.toLocaleString()}</td>
                      <td className="px-5 py-2.5 text-right text-gray-500">
                        {format(parseISO(doc.updatedAt), "PP")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

function InsightsSkeleton() {
  return (
    <div className="space-y-6" data-testid="insights-loading">
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="h-24 bg-gray-100 border border-gray-200 rounded-xl animate-pulse" />
        ))}
      </div>
      <div className="h-72 bg-gray-100 border border-gray-200 rounded-xl animate-pulse" />
      <div className="h-56 bg-gray-100 border border-gray-200 rounded-xl animate-pulse" />
    </div>
  );
}

function KpiTile({
  icon: Icon,
  label,
  value,
  color,
}: Readonly<{
  icon: typeof FileText;
  label: string;
  value: number;
  color: "blue" | "purple" | "green" | "orange";
}>) {
  const colorClasses = {
    blue: "bg-blue-50 text-blue-600",
    purple: "bg-purple-50 text-purple-600",
    green: "bg-green-50 text-green-600",
    orange: "bg-orange-50 text-orange-600",
  };

  return (
    <div className="bg-white rounded-xl border border-gray-200 p-5" data-testid={`kpi-${label}`}>
      <div className="flex items-center gap-3">
        <div className={`w-10 h-10 rounded-lg flex items-center justify-center ${colorClasses[color]}`}>
          <Icon size={20} />
        </div>
        <div>
          <p className="text-2xl font-bold text-gray-900">{value.toLocaleString()}</p>
          <p className="text-xs text-gray-500">{label}</p>
        </div>
      </div>
    </div>
  );
}
