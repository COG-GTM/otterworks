import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Trash2,
  RotateCcw,
  AlertTriangle,
  X,
  File,
  FileText,
  Folder,
  Image,
  Film,
} from "lucide-react";
import { AppShell } from "@/components/layout/app-shell";
import { PageLoader } from "@/components/ui/loading-spinner";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorBoundary } from "@/components/ui/error-boundary";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { documentsApi, filesApi } from "@/lib/api";
import { formatFileSize, formatRelativeTime } from "@/lib/utils";
import toast from "react-hot-toast";
import type { Document, FileItem } from "@/types";

type TrashEntry =
  | { kind: "file"; id: string; name: string; trashedAt?: string; item: FileItem }
  | { kind: "document"; id: string; name: string; trashedAt?: string; item: Document };

export default function TrashPage() {
  return (
    <AppShell>
      <ErrorBoundary>
        <TrashContent />
      </ErrorBoundary>
    </AppShell>
  );
}

function TrashContent() {
  const queryClient = useQueryClient();
  const [deleteTarget, setDeleteTarget] = useState<TrashEntry | null>(null);
  const [showEmptyTrashConfirm, setShowEmptyTrashConfirm] = useState(false);

  const filesQuery = useQuery({
    queryKey: ["files", "trash"],
    queryFn: () => filesApi.getTrashed(),
  });

  const documentsQuery = useQuery({
    queryKey: ["documents", "trash"],
    queryFn: () => documentsApi.getTrashed(),
  });

  const isLoading = filesQuery.isLoading || documentsQuery.isLoading;

  const restoreMutation = useMutation({
    mutationFn: (entry: TrashEntry) =>
      entry.kind === "document"
        ? documentsApi.restore(entry.id)
        : filesApi.restore(entry.id),
    onSuccess: (_data, entry) => {
      queryClient.invalidateQueries({ queryKey: ["files"] });
      queryClient.invalidateQueries({ queryKey: ["documents"] });
      queryClient.invalidateQueries({ queryKey: ["starred"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["storage", "usage"] });
      toast.success(entry.kind === "document" ? "Document restored" : "File restored");
    },
    onError: (_err, entry) =>
      toast.error(
        entry.kind === "document" ? "Failed to restore document" : "Failed to restore file"
      ),
  });

  const permanentDeleteMutation = useMutation({
    mutationFn: (entry: TrashEntry) =>
      entry.kind === "document"
        ? documentsApi.permanentDelete(entry.id)
        : filesApi.permanentDelete(entry.id),
    onSuccess: (_data, entry) => {
      queryClient.invalidateQueries({ queryKey: ["files"] });
      queryClient.invalidateQueries({ queryKey: ["documents"] });
      queryClient.invalidateQueries({ queryKey: ["starred"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["storage", "usage"] });
      toast.success(
        entry.kind === "document"
          ? "Document permanently deleted"
          : "File permanently deleted"
      );
    },
    onError: (_err, entry) =>
      toast.error(
        entry.kind === "document" ? "Failed to delete document" : "Failed to delete file"
      ),
  });

  const fileEntries: TrashEntry[] = (filesQuery.data?.data ?? []).map((item) => ({
    kind: "file",
    id: item.id,
    name: item.name,
    trashedAt: item.trashedAt ?? item.updatedAt,
    item,
  }));

  const documentEntries: TrashEntry[] = (documentsQuery.data?.data ?? []).map((item) => ({
    kind: "document",
    id: item.id,
    name: item.title,
    trashedAt: item.trashedAt ?? item.updatedAt,
    item,
  }));

  const items = [...fileEntries, ...documentEntries].sort((a, b) => {
    const timeA = a.trashedAt ? Date.parse(a.trashedAt) : 0;
    const timeB = b.trashedAt ? Date.parse(b.trashedAt) : 0;
    return (Number.isNaN(timeB) ? 0 : timeB) - (Number.isNaN(timeA) ? 0 : timeA);
  });

  const totalTrashed =
    (filesQuery.data?.total ?? fileEntries.length) +
    (documentsQuery.data?.total ?? documentEntries.length);

  const emptyTrashMutation = useMutation({
    mutationFn: async () => {
      const pageSize = 50;
      let fileBatch = await filesApi.getTrashed(1, pageSize);
      while (fileBatch.data.length > 0) {
        await Promise.all(fileBatch.data.map((item) => filesApi.permanentDelete(item.id)));
        fileBatch = await filesApi.getTrashed(1, pageSize);
      }
      let docBatch = await documentsApi.getTrashed(1, pageSize);
      while (docBatch.data.length > 0) {
        await Promise.all(docBatch.data.map((doc) => documentsApi.permanentDelete(doc.id)));
        docBatch = await documentsApi.getTrashed(1, pageSize);
      }
    },
    onSuccess: () => {
      toast.success("Trash emptied");
    },
    onError: () => toast.error("Failed to empty trash"),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["files"] });
      queryClient.invalidateQueries({ queryKey: ["documents"] });
      queryClient.invalidateQueries({ queryKey: ["starred"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["storage", "usage"] });
    },
  });

  return (
    <div className="max-w-4xl mx-auto space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Trash</h1>
          <p className="text-sm text-gray-500 mt-1">
            Items in trash will be permanently deleted after 30 days
          </p>
        </div>
        {items.length > 0 && (
          <button
            onClick={() => setShowEmptyTrashConfirm(true)}
            disabled={
              emptyTrashMutation.isPending ||
              filesQuery.isError ||
              documentsQuery.isError
            }
            className="flex items-center gap-1.5 px-4 py-2 text-sm font-medium text-red-600 bg-red-50 rounded-lg hover:bg-red-100 transition disabled:opacity-50"
          >
            <Trash2 size={16} />
            Empty Trash
          </button>
        )}
      </div>

      {/* Warning banner */}
      {items.length > 0 && (
        <div className="flex items-center gap-3 p-4 bg-amber-50 border border-amber-200 rounded-xl">
          <AlertTriangle size={18} className="text-amber-600 flex-shrink-0" />
          <p className="text-sm text-amber-800">
            Items in trash are automatically deleted after 30 days. Restore items to keep them.
          </p>
        </div>
      )}

      {/* Trash items */}
      {isLoading ? (
        <PageLoader />
      ) : items.length === 0 ? (
        <EmptyState
          icon={Trash2}
          title="Trash is empty"
          description="Deleted files and documents will appear here"
        />
      ) : (
        <div className="bg-white rounded-xl border border-gray-200 divide-y divide-gray-100 overflow-hidden">
          {items.map((entry) => (
            <TrashRow
              key={`${entry.kind}-${entry.id}`}
              entry={entry}
              onRestore={() => restoreMutation.mutate(entry)}
              onDelete={() => setDeleteTarget(entry)}
              isRestoring={restoreMutation.isPending}
            />
          ))}
        </div>
      )}

      {/* Confirm permanent delete of single item */}
      <ConfirmDialog
        open={deleteTarget !== null}
        title="Permanently delete"
        description={`This will permanently delete ${deleteTarget?.name ?? "this item"}. This action cannot be undone.`}
        confirmLabel="Delete permanently"
        variant="destructive"
        onConfirm={() => {
          if (deleteTarget) permanentDeleteMutation.mutate(deleteTarget);
          setDeleteTarget(null);
        }}
        onCancel={() => setDeleteTarget(null)}
      />

      {/* Confirm empty trash */}
      <ConfirmDialog
        open={showEmptyTrashConfirm}
        title="Empty trash"
        description={`This will permanently delete all ${totalTrashed} item${totalTrashed === 1 ? "" : "s"} in trash. This action cannot be undone.`}
        confirmLabel="Delete all permanently"
        variant="destructive"
        onConfirm={() => {
          emptyTrashMutation.mutate();
          setShowEmptyTrashConfirm(false);
        }}
        onCancel={() => setShowEmptyTrashConfirm(false)}
      />
    </div>
  );
}

function getTrashIcon(entry: TrashEntry) {
  if (entry.kind === "document") return FileText;
  const { item } = entry;
  if (item.isFolder) return Folder;
  if (item.mimeType.startsWith("image/")) return Image;
  if (item.mimeType.startsWith("video/")) return Film;
  if (item.mimeType === "application/pdf" || item.mimeType.includes("document"))
    return FileText;
  return File;
}

function TrashRow({
  entry,
  onRestore,
  onDelete,
  isRestoring,
}: Readonly<{
  entry: TrashEntry;
  onRestore: () => void;
  onDelete: () => void;
  isRestoring: boolean;
}>) {
  const Icon = getTrashIcon(entry);
  const subtitlePrefix =
    entry.kind === "document"
      ? `Document \u00B7 ${entry.item.wordCount} ${entry.item.wordCount === 1 ? "word" : "words"}`
      : entry.item.isFolder
        ? "Folder"
        : formatFileSize(entry.item.size);

  return (
    <div className="flex items-center gap-4 px-5 py-4 hover:bg-gray-50 transition">
      <div className="w-10 h-10 rounded-lg bg-gray-100 flex items-center justify-center flex-shrink-0">
        <Icon size={20} className="text-gray-400" />
      </div>
      <div className="flex-1 min-w-0">
        <p className="text-sm font-medium text-gray-900 truncate">{entry.name}</p>
        <p className="text-xs text-gray-500">
          {subtitlePrefix}
          {entry.trashedAt && ` \u00B7 Deleted ${formatRelativeTime(entry.trashedAt)}`}
        </p>
      </div>
      <div className="flex items-center gap-1">
        <button
          onClick={onRestore}
          disabled={isRestoring}
          className="flex items-center gap-1.5 px-3 py-1.5 text-sm text-otter-600 bg-otter-50 rounded-lg hover:bg-otter-100 transition disabled:opacity-50"
          title="Restore"
        >
          <RotateCcw size={14} />
          Restore
        </button>
        <button
          onClick={onDelete}
          className="flex items-center gap-1.5 px-3 py-1.5 text-sm text-red-600 bg-red-50 rounded-lg hover:bg-red-100 transition"
          title="Delete permanently"
        >
          <X size={14} />
          Delete
        </button>
      </div>
    </div>
  );
}
