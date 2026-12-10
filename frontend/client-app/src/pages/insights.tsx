import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BarChart3, FileText, History, PenLine, Type } from "lucide-react";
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
import { useAuthStore } from "@/stores/auth-store";
import { formatRelativeTime } from "@/lib/utils";
import type { InsightsRangeDays } from "@/types";

const RANGES: InsightsRangeDays[] = [7, 30, 90];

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
  const [days, setDays] = useState<InsightsRangeDays>(30);
  const userId = useAuthStore((s) => s.user?.id);
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["insights", userId, days],
    queryFn: () => insightsApi.get(days),
    staleTime: 0,
    enabled: !!userId,
  });

  const header = (
    <div className="flex items-center justify-between flex-wrap gap-3">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">Writing Insights</h1>
        <p className="text-sm text-gray-500 mt-1">
          Totals cover all your documents; activity covers the last {days} days
        </p>
      </div>
      <div
        className="inline-flex rounded-lg border border-gray-200 bg-white p-0.5"
        role="group"
        aria-label="Date range"
      >
        {RANGES.map((r) => (
          <button
            key={r}
            onClick={() => setDays(r)}
            aria-pressed={days === r}
            data-testid={`range-${r}`}
            className={`px-3 py-1.5 text-sm font-medium rounded-md transition ${
              days === r ? "bg-otter-600 text-white" : "text-gray-600 hover:bg-gray-50"
            }`}
          >
            {r}d
          </button>
        ))}
      </div>
    </div>
  );

  if (isLoading) {
    return (
      <div className="max-w-7xl mx-auto space-y-6" data-testid="insights-loading">
        {header}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="h-24 bg-gray-100 border border-gray-200 rounded-xl animate-pulse" />
          ))}
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="h-72 bg-gray-100 border border-gray-200 rounded-xl animate-pulse" />
          <div className="h-72 bg-gray-100 border border-gray-200 rounded-xl animate-pulse" />
        </div>
        <div className="h-64 bg-gray-100 border border-gray-200 rounded-xl animate-pulse" />
      </div>
    );
  }

  if (isError || !data) {
    return (
      <div className="max-w-7xl mx-auto space-y-6" data-testid="insights-error">
        {header}
        <div className="bg-white border border-gray-200 rounded-xl p-10 text-center">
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
      </div>
    );
  }

  if (data.totals.documents === 0) {
    return (
      <div className="max-w-7xl mx-auto space-y-6">
        {header}
        <div className="bg-white border border-gray-200 rounded-xl" data-testid="insights-empty">
          <EmptyState
            icon={BarChart3}
            title="No writing activity yet"
            description="Create your first document and your insights will appear here."
          />
          <div className="pb-10 -mt-6 text-center">
            <Link
              to="/documents"
              className="text-sm font-medium text-otter-600 hover:underline"
            >
              Go to Documents
            </Link>
          </div>
        </div>
      </div>
    );
  }

  const { totals, activity, wordBuckets, topDocuments } = data;
  const fmt = (n: number) => n.toLocaleString();

  return (
    <div className="max-w-7xl mx-auto space-y-6">
      {header}

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <KpiTile icon={FileText} label="Documents" value={fmt(totals.documents)} color="blue" />
        <KpiTile icon={Type} label="Words" value={fmt(totals.words)} color="purple" />
        <KpiTile icon={History} label="Versions" value={fmt(totals.versions)} color="green" />
        <KpiTile icon={PenLine} label="Avg words / doc" value={fmt(totals.avgWordsPerDoc)} color="orange" />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-white rounded-xl border border-gray-200 p-5" data-testid="activity-chart">
          <h2 className="text-sm font-semibold text-gray-700 mb-3">Activity ({days}d)</h2>
          <ResponsiveContainer width="100%" height={260}>
            <AreaChart data={activity}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
              <XAxis dataKey="date" tick={{ fontSize: 11 }} minTickGap={40} />
              <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
              <Tooltip />
              <Legend />
              <Area
                type="monotone"
                dataKey="edits"
                name="Edits"
                stroke="#2563eb"
                fill="#bfdbfe"
                strokeWidth={1.5}
              />
              <Area
                type="monotone"
                dataKey="created"
                name="Created"
                stroke="#16a34a"
                fill="#bbf7d0"
                strokeWidth={1.5}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
        <div className="bg-white rounded-xl border border-gray-200 p-5" data-testid="word-buckets-chart">
          <h2 className="text-sm font-semibold text-gray-700 mb-3">Documents by length (words)</h2>
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={wordBuckets}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
              <XAxis dataKey="label" tick={{ fontSize: 11 }} />
              <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
              <Tooltip />
              <Bar dataKey="count" name="Documents" fill="#7c3aed" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>

      <div className="bg-white rounded-xl border border-gray-200">
        <div className="px-5 py-4 border-b border-gray-200">
          <h2 className="text-sm font-semibold text-gray-700">Most revised documents</h2>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm" data-testid="top-documents">
            <thead>
              <tr className="text-left text-xs text-gray-500 border-b border-gray-200 bg-gray-50">
                <th className="px-4 py-2.5 font-medium">Title</th>
                <th className="px-4 py-2.5 font-medium text-right">Versions</th>
                <th className="px-4 py-2.5 font-medium text-right">Words</th>
                <th className="px-4 py-2.5 font-medium text-right">Updated</th>
              </tr>
            </thead>
            <tbody>
              {topDocuments.map((doc) => (
                <tr key={doc.id} className="border-b border-gray-100 hover:bg-gray-50">
                  <td className="px-4 py-2.5">
                    <Link
                      to={`/documents/${doc.id}`}
                      className="font-medium text-otter-700 hover:underline"
                    >
                      {doc.title}
                    </Link>
                  </td>
                  <td className="px-4 py-2.5 text-right text-gray-700">{fmt(doc.versions)}</td>
                  <td className="px-4 py-2.5 text-right text-gray-700">{fmt(doc.wordCount)}</td>
                  <td className="px-4 py-2.5 text-right text-gray-500">
                    {formatRelativeTime(doc.updatedAt)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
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
  value: string;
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
          <p className="text-2xl font-bold text-gray-900">{value}</p>
          <p className="text-xs text-gray-500">{label}</p>
        </div>
      </div>
    </div>
  );
}
