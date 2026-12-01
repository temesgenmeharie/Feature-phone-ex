import { FormEvent, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  FolderCheck,
  FolderOpen,
  FolderPlus,
  Lock,
  Pencil,
  PlayCircle,
  Save,
  Smartphone,
  Trash2,
  X,
} from "lucide-react";
import { apiFetch } from "../lib/api";
import { useLabStore } from "../store/useAuthStore";

interface CaseItem {
  id: number;
  case_number: string;
  title: string;
  purpose: string;
  status: string;
  device_owner_ref?: string | null;
  device_description?: string | null;
  notes?: string | null;
}

interface Props {
  onNavigate?: (page: "dashboard" | "devices" | "cases" | "acquisition" | "results" | "reports" | "audit") => void;
}

export function NewExaminationPage({ onNavigate }: Props) {
  const qc = useQueryClient();
  const { token, activeCaseId, setActiveCaseId } = useLabStore();
  const [form, setForm] = useState({
    case_number: "",
    title: "",
    purpose: "",
    device_owner_ref: "",
    device_description: "",
    notes: "",
  });
  const [createdCase, setCreatedCase] = useState<CaseItem | null>(null);
  const [caseToDelete, setCaseToDelete] = useState<CaseItem | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  // Edit Case State
  const [editingCase, setEditingCase] = useState<CaseItem | null>(null);
  const [editForm, setEditForm] = useState({
    title: "",
    purpose: "",
    status: "OPEN",
    device_owner_ref: "",
    device_description: "",
    notes: "",
  });
  const [savingEdit, setSavingEdit] = useState(false);

  const { data: cases = [] } = useQuery({
    queryKey: ["cases"],
    queryFn: () => apiFetch<CaseItem[]>("/cases", {}, token),
    enabled: !!token,
  });

  const activeCase = cases.find((c) => c.id === activeCaseId);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setCreatedCase(null);
    setActionNotice(null);
    const created = await apiFetch<CaseItem>("/cases", { method: "POST", body: JSON.stringify(form) }, token);
    setActiveCaseId(created.id);
    setCreatedCase(created);
    setForm({ case_number: "", title: "", purpose: "", device_owner_ref: "", device_description: "", notes: "" });
    await qc.invalidateQueries({ queryKey: ["cases"] });
    await qc.invalidateQueries({ queryKey: ["dashboard-summary"] });
  }

  function handleOpenCase(c: CaseItem) {
    setActiveCaseId(c.id);
    if (onNavigate) {
      onNavigate("devices");
    }
  }

  function startEdit(c: CaseItem) {
    setEditingCase(c);
    setEditForm({
      title: c.title || "",
      purpose: c.purpose || "",
      status: c.status || "OPEN",
      device_owner_ref: c.device_owner_ref || "",
      device_description: c.device_description || "",
      notes: c.notes || "",
    });
  }

  async function onSaveEdit(e: FormEvent) {
    e.preventDefault();
    if (!editingCase) return;
    setSavingEdit(true);
    try {
      const updated = await apiFetch<CaseItem>(
        `/cases/${editingCase.id}`,
        { method: "PATCH", body: JSON.stringify(editForm) },
        token
      );
      setActionNotice(`Case ${updated.case_number} was successfully updated.`);
      setEditingCase(null);
      await qc.invalidateQueries({ queryKey: ["cases"] });
      await qc.invalidateQueries({ queryKey: ["dashboard-summary"] });
    } catch (err) {
      alert(`Failed to update case: ${(err as Error).message}`);
    } finally {
      setSavingEdit(false);
    }
  }

  async function confirmDeleteCase() {
    if (!caseToDelete) return;
    setDeleting(true);
    try {
      await apiFetch<{ message: string }>(`/cases/${caseToDelete.id}`, { method: "DELETE" }, token);
      if (activeCaseId === caseToDelete.id) {
        setActiveCaseId(null);
      }
      if (createdCase?.id === caseToDelete.id) {
        setCreatedCase(null);
      }
      if (editingCase?.id === caseToDelete.id) {
        setEditingCase(null);
      }
      setActionNotice(`Case ${caseToDelete.case_number} was permanently deleted.`);
      setCaseToDelete(null);
      await qc.invalidateQueries({ queryKey: ["cases"] });
      await qc.invalidateQueries({ queryKey: ["dashboard-summary"] });
    } catch (err) {
      alert(`Failed to delete case: ${(err as Error).message}`);
    } finally {
      setDeleting(false);
    }
  }

  return (
    <div className="space-y-6">
      {/* Edit Case Modal */}
      {editingCase && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 backdrop-blur-sm p-4 overflow-y-auto">
          <div className="w-full max-w-lg rounded-2xl border border-sky-800/80 bg-slate-900 p-6 space-y-4 shadow-2xl my-8">
            <div className="flex items-center justify-between pb-3 border-b border-slate-800">
              <div className="flex items-center gap-2.5">
                <div className="rounded-lg bg-sky-950 p-2 text-sky-400 border border-sky-800">
                  <Pencil className="h-5 w-5" />
                </div>
                <div>
                  <h3 className="text-base font-bold text-slate-100">Edit Examination Case</h3>
                  <p className="text-xs text-sky-400 font-mono font-semibold">{editingCase.case_number}</p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setEditingCase(null)}
                className="text-slate-400 hover:text-slate-200 p-1.5 rounded-lg hover:bg-slate-800 transition"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <form onSubmit={onSaveEdit} className="space-y-3.5">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs text-slate-400 mb-1 flex items-center gap-1">
                    <Lock className="h-3 w-3 text-slate-500" />
                    Case Number (Immutable)
                  </label>
                  <input
                    disabled
                    value={editingCase.case_number}
                    className="w-full rounded-lg border border-slate-800 bg-slate-950/80 px-3 py-2 text-sm text-slate-400 font-mono cursor-not-allowed"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-400 mb-1">Case Status</label>
                  <select
                    value={editForm.status}
                    onChange={(e) => setEditForm({ ...editForm, status: e.target.value })}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
                  >
                    <option value="OPEN">OPEN</option>
                    <option value="CLOSED">CLOSED</option>
                    <option value="ARCHIVED">ARCHIVED</option>
                  </select>
                </div>
              </div>

              <div>
                <label className="block text-xs text-slate-400 mb-1">Case Title *</label>
                <input
                  required
                  value={editForm.title}
                  onChange={(e) => setEditForm({ ...editForm, title: e.target.value })}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <div>
                <label className="block text-xs text-slate-400 mb-1">Examination Purpose *</label>
                <input
                  required
                  value={editForm.purpose}
                  onChange={(e) => setEditForm({ ...editForm, purpose: e.target.value })}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs text-slate-400 mb-1">Device Owner / Reference</label>
                  <input
                    value={editForm.device_owner_ref}
                    onChange={(e) => setEditForm({ ...editForm, device_owner_ref: e.target.value })}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-400 mb-1">Device Description</label>
                  <input
                    value={editForm.device_description}
                    onChange={(e) => setEditForm({ ...editForm, device_description: e.target.value })}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs text-slate-400 mb-1">Examination Notes</label>
                <textarea
                  rows={3}
                  value={editForm.notes}
                  onChange={(e) => setEditForm({ ...editForm, notes: e.target.value })}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <div className="flex items-center justify-end gap-3 pt-3 border-t border-slate-800">
                <button
                  type="button"
                  disabled={savingEdit}
                  onClick={() => setEditingCase(null)}
                  className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-700 transition"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingEdit}
                  className="rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500 transition shadow flex items-center gap-1.5"
                >
                  <Save className="h-3.5 w-3.5" />
                  {savingEdit ? "Saving..." : "Save Changes"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Delete Confirmation Modal */}
      {caseToDelete && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 backdrop-blur-sm p-4">
          <div className="w-full max-w-md rounded-2xl border border-rose-900/60 bg-slate-900 p-6 space-y-4 shadow-2xl">
            <div className="flex items-center gap-3">
              <div className="rounded-full bg-rose-950/80 p-2.5 text-rose-400 border border-rose-800">
                <AlertTriangle className="h-6 w-6" />
              </div>
              <div>
                <h3 className="text-base font-bold text-slate-100">Permanently Delete Case?</h3>
                <p className="text-xs text-slate-400 font-mono">{caseToDelete.case_number}</p>
              </div>
            </div>
            <p className="text-xs text-slate-300 leading-relaxed">
              Are you sure you want to delete case <span className="font-semibold text-slate-100">"{caseToDelete.title}"</span>?
              This will permanently remove the case and all associated device records, acquisitions, extracted call logs, SMS messages, and SHA-256 evidence hashes.
            </p>
            <div className="flex items-center justify-end gap-3 pt-2 border-t border-slate-800">
              <button
                type="button"
                disabled={deleting}
                onClick={() => setCaseToDelete(null)}
                className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-700 transition"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={confirmDeleteCase}
                className="rounded-lg bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-500 transition shadow flex items-center gap-1.5"
              >
                <Trash2 className="h-3.5 w-3.5" />
                {deleting ? "Deleting..." : "Permanently Delete Case"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Action Notice Toast/Banner */}
      {actionNotice && (
        <div className="rounded-xl border border-sky-800 bg-sky-950/60 p-3.5 flex items-center justify-between text-xs text-sky-200">
          <span>{actionNotice}</span>
          <button
            type="button"
            onClick={() => setActionNotice(null)}
            className="text-sky-400 hover:text-sky-200 font-semibold"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Active Case Banner */}
      {activeCase && (
        <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 rounded-xl border border-sky-800/60 bg-sky-950/30 p-4">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-lg bg-sky-900/50 text-sky-400">
              <FolderCheck className="h-6 w-6" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-xs uppercase font-semibold text-sky-400 tracking-wider">Active Examination Case</span>
                <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-950 border border-emerald-700 text-emerald-300 font-medium uppercase">
                  {activeCase.status}
                </span>
              </div>
              <p className="text-base font-bold text-slate-100 font-mono">{activeCase.case_number}</p>
              <p className="text-xs text-slate-300">{activeCase.title}</p>
            </div>
          </div>
          <div className="flex items-center gap-2 w-full sm:w-auto">
            <button
              type="button"
              onClick={() => onNavigate?.("devices")}
              className="flex-1 sm:flex-initial flex items-center justify-center gap-2 rounded-lg bg-sky-600 hover:bg-sky-500 text-white px-4 py-2 text-xs font-semibold shadow transition"
            >
              <Smartphone className="h-4 w-4" />
              Connect & Acquire Device
              <ChevronRight className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => onNavigate?.("acquisition")}
              className="flex-1 sm:flex-initial flex items-center justify-center gap-2 rounded-lg border border-slate-700 bg-slate-900 hover:bg-slate-800 text-slate-200 px-3 py-2 text-xs font-medium transition"
            >
              <PlayCircle className="h-4 w-4 text-emerald-400" />
              Acquisition Lab
            </button>
            <button
              type="button"
              onClick={() => startEdit(activeCase)}
              className="p-2 rounded-lg border border-slate-800 bg-slate-900 hover:border-sky-700 hover:bg-sky-950/50 text-slate-400 hover:text-sky-300 transition"
              title={`Edit case ${activeCase.case_number}`}
            >
              <Pencil className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => setCaseToDelete(activeCase)}
              className="p-2 rounded-lg border border-slate-800 bg-slate-900 hover:border-rose-800 hover:bg-rose-950/50 text-slate-400 hover:text-rose-300 transition"
              title={`Delete case ${activeCase.case_number}`}
            >
              <Trash2 className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}

      {/* Success banner right after creating a case */}
      {createdCase && (
        <div className="rounded-xl border border-emerald-700 bg-emerald-950/60 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4 shadow-lg">
          <div className="flex items-center gap-3">
            <CheckCircle2 className="h-6 w-6 text-emerald-400 shrink-0" />
            <div>
              <p className="font-semibold text-emerald-200 text-sm">
                Case registered successfully: <span className="font-mono text-emerald-100 font-bold">{createdCase.case_number}</span>
              </p>
              <p className="text-xs text-emerald-300/80">Selected as the active case. You can now open it to connect the device.</p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => handleOpenCase(createdCase)}
            className="flex items-center justify-center gap-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white px-4 py-2 text-xs font-bold shadow transition"
          >
            <FolderOpen className="h-4 w-4" />
            Open Case & Connect Device
            <ChevronRight className="h-4 w-4" />
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Form to register new case */}
        <form onSubmit={onSubmit} className="rounded-xl border border-slate-800 bg-slate-900 p-6 space-y-4">
          <div className="flex items-center gap-2.5 pb-2 border-b border-slate-800">
            <FolderPlus className="h-5 w-5 text-sky-400" />
            <h2 className="text-lg font-semibold text-slate-100">Register New Examination Case</h2>
          </div>
          {[
            ["case_number", "Case Number (e.g. CASE-2026-010)", true],
            ["title", "Case Title", true],
            ["purpose", "Examination Purpose", true],
            ["device_owner_ref", "Device Owner / Reference", false],
            ["device_description", "Device Description", false],
          ].map(([key, label, req]) => (
            <div key={String(key)}>
              <label className="block text-xs text-slate-400 mb-1">{label}</label>
              <input
                required={Boolean(req)}
                value={form[key as keyof typeof form]}
                onChange={(e) => setForm({ ...form, [key as string]: e.target.value })}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
              />
            </div>
          ))}
          <div>
            <label className="block text-xs text-slate-400 mb-1">Examination Notes</label>
            <textarea
              rows={3}
              value={form.notes}
              onChange={(e) => setForm({ ...form, notes: e.target.value })}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
            />
          </div>
          <button
            type="submit"
            className="w-full sm:w-auto rounded-lg bg-sky-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-sky-500 transition shadow"
          >
            Create Examination Case
          </button>
        </form>

        {/* Existing cases list with working Open Case, Edit, and Delete actions */}
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-6 space-y-3 flex flex-col">
          <div className="flex items-center justify-between pb-2 border-b border-slate-800">
            <h3 className="text-lg font-semibold text-slate-100">Select & Manage Examination Cases</h3>
            <span className="text-xs text-slate-400">{cases.length} cases available</span>
          </div>

          <div className="space-y-2.5 max-h-[500px] overflow-y-auto pr-1">
            {cases.length === 0 ? (
              <p className="text-sm text-slate-400 py-8 text-center">No cases created yet. Register your first case above.</p>
            ) : (
              cases.map((c) => {
                const isActive = activeCaseId === c.id;
                return (
                  <div
                    key={c.id}
                    onClick={() => setActiveCaseId(c.id)}
                    className={`cursor-pointer rounded-lg border p-4 transition ${isActive
                        ? "border-sky-500 bg-sky-950/40 shadow-sm"
                        : "border-slate-800 bg-slate-950/60 hover:border-slate-700 hover:bg-slate-950"
                      }`}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="space-y-1 min-w-0 flex-1">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="font-mono font-bold text-sky-300 text-sm">{c.case_number}</span>
                          <span className="text-[10px] uppercase px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-slate-300 font-medium">
                            Status: {c.status}
                          </span>
                          {isActive && (
                            <span className="text-[10px] uppercase px-2 py-0.5 rounded bg-sky-900/80 border border-sky-500 text-sky-200 font-semibold flex items-center gap-1">
                              <CheckCircle2 className="h-3 w-3 text-sky-400" />
                              Active Case
                            </span>
                          )}
                        </div>
                        <p className="text-sm font-medium text-slate-100 truncate">{c.title}</p>
                        {c.purpose && <p className="text-xs text-slate-400 line-clamp-1">{c.purpose}</p>}
                      </div>

                      <div className="flex items-center gap-1.5 shrink-0">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            handleOpenCase(c);
                          }}
                          className="flex items-center gap-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-xs font-semibold px-3 py-2 transition shadow active:scale-95"
                          title={`Open case ${c.case_number} and proceed to device connection`}
                        >
                          <FolderOpen className="h-3.5 w-3.5" />
                          Open Case
                          <ChevronRight className="h-3.5 w-3.5" />
                        </button>

                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            startEdit(c);
                          }}
                          className="flex items-center justify-center rounded-lg border border-slate-800 hover:border-sky-700 bg-slate-900 hover:bg-sky-950/70 text-slate-400 hover:text-sky-300 p-2 transition shadow active:scale-95"
                          title={`Edit case ${c.case_number}`}
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>

                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setCaseToDelete(c);
                          }}
                          className="flex items-center justify-center rounded-lg border border-slate-800 hover:border-rose-800 bg-slate-900 hover:bg-rose-950/70 text-slate-400 hover:text-rose-300 p-2 transition shadow active:scale-95"
                          title={`Delete case ${c.case_number}`}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
