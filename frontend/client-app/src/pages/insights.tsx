import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { formatDistanceToNow, parseISO } from "date-fns";
import { FileText, GitCommitHorizontal, Plus, Sigma, Type } from "lucide-react";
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
import { ErrorBoundary } from "@/components/ui/error-boundary";
import { documentsApi, insightsApi } from "@/lib/api";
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
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [days, setDays] = useState<InsightsRange>(30);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["documents", "insights", days],
    queryFn: () => insightsApi.get(days),
    placeholderData: keepPreviousData,
    refetchOnMount: "always",
  });

  const createMutation = useMutation({
    mutationFn: (title: string) => documentsApi.create(title),
    onSuccess: (doc) => {
      queryClient.invalidateQueries({ queryKey: ["documents"] });
      queryClient.invalidateQueries({ queryKey: ["storage", "usage"] });
      navigate(`/documents/${doc.id}`);
    },
    onError: () => toast.error("Failed to create document"),
  });

  const header = (
    <div className="flex items-center justify-between flex-wrap gap-3">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">Insights</h1>
        <p className="text-sm text-gray-500 mt-1">Your writing activity over the last {days} days</p>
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
        <div
          className="bg-white border border-gray-200 rounded-xl p-10 text-center"
          data-testid="insights-empty"
        >
          <FileText size={40} className="mx-auto text-gray-300" />
          <h2 className="text-lg font-semibold text-gray-900 mt-3">No writing yet</h2>
          <p className="text-sm text-gray-500 mt-2">
            Create your first document to start seeing insights about your writing.
          </p>
          <button
            onClick={() => createMutation.mutate("Untitled document")}
            disabled={createMutation.isPending}
            className="mt-4 inline-flex items-center gap-2 px-4 py-2 bg-otter-600 text-white rounded-lg hover:bg-otter-700 transition text-sm font-medium disabled:opacity-50"
          >
            <Plus size={16} />
            Create a document
          </button>
        </div>
      </div>
    );
  }

  const { totals } = data;

  return (
    <div className="max-w-7xl mx-auto space-y-6">
      {header}

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <KpiTile icon={FileText} label="Documents" value={totals.documents} color="blue" />
        <KpiTile icon={Type} label="Words" value={totals.words} color="purple" />
        <KpiTile icon={GitCommitHorizontal} label="Versions" value={totals.versions} color="green" />
        <KpiTile icon={Sigma} label="Avg words/doc" value={totals.avgWordsPerDoc} color="orange" />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-white rounded-xl border border-gray-200 p-5" data-testid="activity-chart">
          <h2 className="text-sm font-semibold text-gray-700 mb-3">Activity ({data.activity.length}d)</h2>
          <ResponsiveContainer width="100%" height={260}>
            <AreaChart data={data.activity}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
              <XAxis
                dataKey="date"
                tick={{ fontSize: 11 }}
                minTickGap={30}
                tickFormatter={(d: string) => d.slice(5)}
              />
              <YAxis tick={{ fontSize: 11 }} allowDecimals={false} />
              <Tooltip />
              <Legend />
              <Area
                type="monotone"
                dataKey="edits"
                name="Edits"
                stroke="#7c3aed"
                fill="#ede9fe"
                strokeWidth={1.5}
              />
              <Area
                type="monotone"
                dataKey="created"
                name="Created"
                stroke="#16a34a"
                fill="#dcfce7"
                strokeWidth={1.5}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
        <div className="bg-white rounded-xl border border-gray-200 p-5" data-testid="word-buckets-chart">
          <h2 className="text-sm font-semibold text-gray-700 mb-3">Documents by word count</h2>
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={data.wordBuckets}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
              <XAxis dataKey="label" tick={{ fontSize: 11 }} />
              <YAxis tick={{ fontSize: 11 }} allowDecimals={false} />
              <Tooltip />
              <Bar dataKey="count" name="Documents" fill="#ea580c" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>

      <div className="bg-white rounded-xl border border-gray-200">
        <div className="p-4 border-b border-gray-200">
          <h2 className="text-sm font-semibold text-gray-700">Most edited documents</h2>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm" data-testid="top-documents">
            <thead className="bg-gray-50 text-gray-500 text-left">
              <tr>
                <th className="px-4 py-2.5 font-medium">Title</th>
                <th className="px-4 py-2.5 font-medium text-right">Versions</th>
                <th className="px-4 py-2.5 font-medium text-right">Words</th>
                <th className="px-4 py-2.5 font-medium text-right">Last updated</th>
              </tr>
            </thead>
            <tbody>
              {data.topDocuments.map((doc) => (
                <tr key={doc.id} className="border-t border-gray-100 hover:bg-gray-50">
                  <td className="px-4 py-2.5">
                    <Link to={`/documents/${doc.id}`} className="text-otter-700 hover:underline font-medium">
                      {doc.title || "Untitled document"}
                    </Link>
                  </td>
                  <td className="px-4 py-2.5 text-right text-gray-700">{doc.versions}</td>
                  <td className="px-4 py-2.5 text-right text-gray-700">
                    {doc.wordCount.toLocaleString("en-US")}
                  </td>
                  <td className="px-4 py-2.5 text-right text-gray-500">
                    {formatDistanceToNow(parseISO(doc.updatedAt), { addSuffix: true })}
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
          <p className="text-2xl font-bold text-gray-900">{value.toLocaleString("en-US")}</p>
          <p className="text-xs text-gray-500">{label}</p>
        </div>
      </div>
    </div>
  );
}
