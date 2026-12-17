"use client";

import { DiffEditor, loader, type DiffOnMount } from "@monaco-editor/react";
import { useEffect, useRef } from "react";

import type { ReviewFileDetail } from "@/lib/schemas";
import { cn } from "@/components/ui";

let monacoConfigured = false;

function configureMonaco() {
  if (!monacoConfigured) {
    loader.config({ paths: { vs: "/monaco/vs" } });
    monacoConfigured = true;
  }
}

if (typeof window !== "undefined") {
  configureMonaco();
}

const LANGUAGE_MAP: Record<string, string> = {
  python: "python",
  javascript: "javascript",
  typescript: "typescript",
  other: "plaintext",
};

export function DiffViewer({
  file,
  sideBySide,
  highlightLine,
}: {
  file: ReviewFileDetail;
  sideBySide: boolean;
  highlightLine?: number | null;
}) {
  const diffEditorRef = useRef<Parameters<DiffOnMount>[0] | null>(null);

  useEffect(() => {
    if (diffEditorRef.current && highlightLine) {
      const line = Math.max(1, highlightLine);
      const editor = diffEditorRef.current.getModifiedEditor();
      editor.revealLineInCenter(line);
      editor.setPosition({ lineNumber: line, column: 1 });
    }
  }, [highlightLine, file.file_id]);

  const hasMonacoContent =
    !file.is_binary && (file.new_content !== null || file.old_content !== null);

  function handleMount(editor: Parameters<DiffOnMount>[0]) {
    diffEditorRef.current = editor;
    editor.updateOptions({ readOnly: true });
    editor.getModifiedEditor().updateOptions({ readOnly: true });
  }

  return (
    <div className="space-y-3">
      {file.content_truncated ? (
        <p
          role="note"
          className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-950"
        >
          Large file content was truncated for display. Findings and line mappings are still from the
          original reviewed snapshot.
        </p>
      ) : null}
      {file.is_binary ? (
        <div className="rounded-md border border-slate-200 bg-slate-50 p-4 text-sm text-slate-700">
          Binary file change. Content is not displayed.
        </div>
      ) : hasMonacoContent ? (
        <div
          className="overflow-hidden rounded-lg border border-slate-200"
          aria-label={`Read-only diff for ${file.path}`}
        >
          <DiffEditor
            height="480px"
            language={LANGUAGE_MAP[file.language] ?? "plaintext"}
            theme="vs-light"
            original={file.old_content ?? ""}
            modified={file.new_content ?? ""}
            onMount={handleMount}
            loading={<div className="p-4 text-sm text-slate-600">Loading diff editor…</div>}
            options={{
              readOnly: true,
              renderSideBySide: sideBySide,
              minimap: { enabled: false },
              scrollBeyondLastLine: false,
              fontSize: 13,
              automaticLayout: true,
              wordWrap: "on",
              diffWordWrap: "on",
              renderOverviewRuler: false,
            }}
          />
        </div>
      ) : null}

      <details className="rounded-lg border border-slate-200 bg-white" open>
        <summary className="cursor-pointer px-4 py-2 text-sm font-medium text-slate-800">
          Accessible unified hunks ({file.hunks.length})
        </summary>
        <div className="max-h-96 overflow-auto border-t border-slate-200">
          {file.hunks.length === 0 ? (
            <p className="p-4 text-sm text-slate-600">No textual hunks for this file.</p>
          ) : (
            <div className="divide-y divide-slate-200">
              {file.hunks.map((hunk, hunkIndex) => (
                <div key={`${hunk.old_start}-${hunk.new_start}-${hunkIndex}`} className="font-mono text-xs">
                  <div className="bg-slate-100 px-3 py-1.5 text-slate-600">
                    @@ -{hunk.old_start},{hunk.old_count} +{hunk.new_start},{hunk.new_count} @@{" "}
                    {hunk.section}
                  </div>
                  {hunk.lines.map((line, lineIndex) => (
                    <div
                      key={`${hunkIndex}-${lineIndex}-${line.new_line ?? line.old_line ?? 0}`}
                      data-diff-line={line.new_line ?? ""}
                      data-kind={line.kind}
                      className={cn(
                        "grid grid-cols-[3.5rem_3.5rem_1.25rem_1fr] whitespace-pre-wrap px-2",
                        line.kind === "add" && "bg-emerald-50 text-emerald-950",
                        line.kind === "del" && "bg-red-50 text-red-950",
                      )}
                    >
                      <span className="text-right text-slate-400">{line.old_line ?? ""}</span>
                      <span className="text-right text-slate-400">{line.new_line ?? ""}</span>
                      <span className="text-slate-500">
                        {line.kind === "add" ? "+" : line.kind === "del" ? "-" : " "}
                      </span>
                      <span>{line.content}</span>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}
        </div>
      </details>
    </div>
  );
}
