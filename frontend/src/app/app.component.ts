import { Component, OnInit, ViewChild, ElementRef, AfterViewChecked } from '@angular/core';
import { HttpClient } from '@angular/common/http';

interface ChatMessage {
  role: string;
  content: string;
  sources?: string[];
  tools?: string[];
  gitComparison?: any;
  metadata?: any;
}

interface SessionDocument {
  id: string;
  filename: string;
  created_at?: string;
}

interface ChatSession {
  id: string;
  title: string;
  messages?: ChatMessage[];
  documents?: SessionDocument[];
  pull_request_workflows?: any[];
}

@Component({
  selector: 'app-root',
  templateUrl: './app.component.html'
})
export class AppComponent implements OnInit, AfterViewChecked {
  @ViewChild('messagesContainer') private messagesContainer?: ElementRef;
  @ViewChild('fileInput') private fileInput?: ElementRef<HTMLInputElement>;

  api = 'http://127.0.0.1:8000';
  sessions: ChatSession[] = [];
  activeSession: ChatSession | null = null;
  messages: ChatMessage[] = [];
  documents: SessionDocument[] = [];
  pullRequestWorkflows: any[] = [];
  input = '';
  busy = false;
  busyMessage = 'Thinking...';
  uploading = false;
  uploadingFileName = '';
  deletingDocIds = new Set<string>();
  status = '';
  pullRequestBusy = false;
  confirmPullRequest = false;
  private shouldScroll = false;
  private selectionSaveTimer: ReturnType<typeof setTimeout> | null = null;
  private selectionSaveSequence = 0;

  constructor(private http: HttpClient) {}

  ngOnInit(): void {
    this.loadSessions();
  }

  ngAfterViewChecked(): void {
    if (this.shouldScroll) {
      this.scrollToBottom();
      this.shouldScroll = false;
    }
  }

  private scrollToBottom(): void {
    try {
      if (this.messagesContainer) {
        const el = this.messagesContainer.nativeElement;
        el.scrollTop = el.scrollHeight;
      }
    } catch {}
  }

  loadSessions(): void {
    this.http.get<ChatSession[]>(`${this.api}/api/sessions`).subscribe({
      next: rows => (this.sessions = rows),
      error: () => (this.status = 'Cannot reach FastAPI backend. Make sure it is running.')
    });
  }

  newChat(): void {
    this.resetPullRequestUi();
    this.http.post<ChatSession>(`${this.api}/api/sessions`, {}).subscribe({
      next: s => {
        this.activeSession = s;
        this.messages = [];
        this.documents = s.documents || [];
        this.pullRequestWorkflows = [];
        this.status = '';
        this.loadSessions();
      },
      error: () => (this.status = 'Failed to create a new chat session.')
    });
  }

  openChat(s: ChatSession): void {
    this.resetPullRequestUi();
    this.http.get<ChatSession>(`${this.api}/api/sessions/${s.id}`).subscribe({
      next: full => {
        this.activeSession = full;
        this.messages = (full.messages || []).map((message: any) => ({
          ...message,
          gitComparison: message.metadata?.git_comparison || undefined
        }));
        this.documents = full.documents || [];
        this.pullRequestWorkflows = full.pull_request_workflows || [];
        this.confirmPullRequest = false;
        this.status = '';
        this.shouldScroll = true;
      },
      error: () => (this.status = 'Failed to load chat session.')
    });
  }

  deleteChat(s: ChatSession, event: Event): void {
    event.stopPropagation();
    this.http.delete(`${this.api}/api/sessions/${s.id}`).subscribe({
      next: () => {
        if (this.activeSession?.id === s.id) {
          this.resetPullRequestUi();
          this.activeSession = null;
          this.messages = [];
          this.documents = [];
          this.pullRequestWorkflows = [];
          this.status = '';
        }
        this.loadSessions();
      },
      error: () => (this.status = 'Failed to delete chat session.')
    });
  }

  onKeyDown(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      this.send();
    }
  }

  send(): void {
    const text = this.input.trim();
    if (!text || this.busy) return;
    if (!this.activeSession) {
      this.status = 'Create or select a chat first.';
      return;
    }

    // Optimistically update session title in UI if it is still "New chat"
    if (this.activeSession.title === 'New chat') {
      const preview = text.length > 42 ? text.slice(0, 42) + '...' : text;
      this.activeSession.title = preview;
      const inList = this.sessions.find(s => s.id === this.activeSession?.id);
      if (inList) inList.title = preview;
    }

    this.input = '';
    this.messages.push({ role: 'user', content: text });
    this.busy = true;
    this.busyMessage = /compare|comparison|difference|diff/i.test(text)
      ? 'Comparing remote branches and preparing line-by-line changes...'
      : 'Thinking...';
    this.shouldScroll = true;

    this.http.post<any>(`${this.api}/api/chat`, {
      session_id: this.activeSession.id,
      message: text
    }).subscribe({
      next: result => {
        // Deduplicate RAG source filenames
        const uniqueSources: string[] = Array.from(
          new Set<string>((result.sources || []).map((x: any) => x.filename))
        );

        this.messages.push({
          role: 'assistant',
          content: result.answer,
          sources: uniqueSources,
          tools: result.tools_used || [],
          gitComparison: result.git_comparison || undefined
        });
        const details: string[] = [];
        if (result.mcp_servers_used?.length) {
          const labels: Record<string, string> = {
            calculator: 'Calculator',
            countries: 'Countries',
            repository: 'Repository Intelligence'
          };
          details.push(
            `MCP: ${result.mcp_servers_used.map((name: string) => labels[name] || name).join(', ')}`
          );
        }
        if (result.tools_used?.length) {
          details.push(`Tools: ${Array.from(new Set(result.tools_used)).join(', ')}`);
        }
        if (uniqueSources.length) {
          details.push(`RAG sources: ${uniqueSources.join(', ')}`);
        }

        this.status = details.join(' · ');
        this.busy = false;
        this.busyMessage = 'Thinking...';
        this.shouldScroll = true;
        this.loadSessions();
      },
      error: err => {
        this.messages.push({
          role: 'assistant',
          content: err.error?.detail || 'Request failed. Please check the backend connection.'
        });
        this.busy = false;
        this.busyMessage = 'Thinking...';
        this.shouldScroll = true;
      }
    });
  }

  workflowForComparison(comparison: any): any {
    if (!comparison) return null;
    return [...this.pullRequestWorkflows].reverse().find(workflow =>
      workflow.status !== 'cancelled' &&
      workflow.comparison?.source_branch === comparison.source_branch &&
      workflow.comparison?.target_branch === comparison.target_branch &&
      workflow.comparison?.source_commit === comparison.source_commit &&
      workflow.comparison?.target_commit === comparison.target_commit
    ) || null;
  }

  canSelectPullRequestChanges(workflow: any): boolean {
    return workflow?.status === 'selecting' || workflow?.status === 'preview_ready';
  }

  isWholeFileSelected(workflow: any, path: string): boolean {
    return (workflow?.selection?.files || []).includes(path);
  }

  isHunkSelected(workflow: any, path: string, index: number): boolean {
    return (workflow?.selection?.hunks?.[path] || []).includes(index);
  }

  hasPullRequestSelection(workflow: any): boolean {
    const selection = workflow?.selection;
    return !!selection && ((selection.files || []).length > 0 ||
      Object.values(selection.hunks || {}).some((indexes: any) => indexes.length > 0));
  }

  startPullRequest(comparison: any): void {
    if (!this.activeSession || this.pullRequestBusy) return;
    const sessionId = this.activeSession.id;
    this.pullRequestBusy = true;
    this.status = 'Preparing a reviewable GitHub pull request…';
    this.http.post<any>(
      `${this.api}/api/sessions/${sessionId}/pull-requests`,
      { source_branch: comparison.source_branch, target_branch: comparison.target_branch }
    ).subscribe({
      next: workflow => {
        if (this.activeSession?.id !== sessionId) {
          this.pullRequestBusy = false;
          return;
        }
        this.pullRequestWorkflows = [...this.pullRequestWorkflows, workflow];
        const message = this.messages.find(item => item.gitComparison === comparison);
        if (message) message.gitComparison = workflow.comparison;
        this.pullRequestBusy = false;
        this.status = 'Choose whole files or individual change sections, then preview before publishing.';
        this.shouldScroll = true;
      },
      error: error => {
        this.pullRequestBusy = false;
        if (this.activeSession?.id !== sessionId) return;
        this.status = error.error?.detail || 'Could not prepare the pull request workflow.';
      }
    });
  }

  toggleWholeFile(workflow: any, path: string, event: Event): void {
    if (!this.canSelectPullRequestChanges(workflow)) return;
    const checked = (event.target as HTMLInputElement).checked;
    const selection = workflow.selection || { files: [], hunks: {} };
    const files = new Set<string>(selection.files || []);
    const hunks = { ...(selection.hunks || {}) };
    if (checked) {
      files.add(path);
      delete hunks[path];
    } else {
      files.delete(path);
    }
    workflow.selection = { files: Array.from(files), hunks };
    this.invalidatePullRequestPreview(workflow);
  }

  togglePullRequestHunk(workflow: any, path: string, index: number, event: Event): void {
    if (!this.canSelectPullRequestChanges(workflow) || this.isWholeFileSelected(workflow, path)) return;
    const checked = (event.target as HTMLInputElement).checked;
    const selection = workflow.selection || { files: [], hunks: {} };
    const hunks = { ...(selection.hunks || {}) };
    const indexes = new Set<number>(hunks[path] || []);
    if (checked) indexes.add(index);
    else indexes.delete(index);
    if (indexes.size) hunks[path] = Array.from(indexes).sort((a, b) => a - b);
    else delete hunks[path];
    workflow.selection = { files: selection.files || [], hunks };
    this.invalidatePullRequestPreview(workflow);
  }

  invalidatePullRequestPreview(workflow: any): void {
    workflow.status = 'selecting';
    workflow.preview = null;
    workflow.error = null;
    this.confirmPullRequest = false;
    this.schedulePullRequestDraftSave(workflow);
  }

  schedulePullRequestDraftSave(workflow: any): void {
    if (!this.activeSession) return;
    if (this.selectionSaveTimer) clearTimeout(this.selectionSaveTimer);
    const sequence = ++this.selectionSaveSequence;
    const sessionId = this.activeSession.id;
    this.selectionSaveTimer = setTimeout(() => {
      this.http.put<any>(
        `${this.api}/api/sessions/${sessionId}/pull-requests/${workflow.id}/selection`,
        this.pullRequestPayload(workflow)
      ).subscribe({
        next: saved => {
          if (sequence === this.selectionSaveSequence && this.activeSession?.id === sessionId) {
            this.replacePullRequestWorkflow(saved);
          }
        },
        error: error => {
          if (sequence === this.selectionSaveSequence && this.activeSession?.id === sessionId) {
            workflow.error = error.error?.detail || 'Could not save this pull request draft.';
          }
        }
      });
    }, 250);
  }

  previewPullRequest(workflow: any): void {
    if (!this.activeSession || this.pullRequestBusy) return;
    const sessionId = this.activeSession.id;
    if (this.selectionSaveTimer) clearTimeout(this.selectionSaveTimer);
    this.selectionSaveTimer = null;
    this.pullRequestBusy = true;
    workflow.error = null;
    this.http.post<any>(
      `${this.api}/api/sessions/${sessionId}/pull-requests/${workflow.id}/preview`,
      this.pullRequestPayload(workflow)
    ).subscribe({
      next: preview => {
        this.pullRequestBusy = false;
        if (this.activeSession?.id !== sessionId) return;
        this.replacePullRequestWorkflow(preview);
        this.confirmPullRequest = false;
        this.status = 'Preview is ready. Review the selected changes before creating the pull request.';
        this.shouldScroll = true;
      },
      error: error => {
        this.pullRequestBusy = false;
        if (this.activeSession?.id !== sessionId) return;
        workflow.error = error.error?.detail || 'Could not build the selected-change preview.';
      }
    });
  }

  createPullRequest(workflow: any): void {
    if (!this.activeSession || !this.confirmPullRequest || this.pullRequestBusy ||
        workflow.status !== 'preview_ready') return;
    const sessionId = this.activeSession.id;
    this.pullRequestBusy = true;
    workflow.status = 'creating';
    workflow.error = null;
    this.http.post<any>(
      `${this.api}/api/sessions/${sessionId}/pull-requests/${workflow.id}/create`,
      { confirmed: true }
    ).subscribe({
      next: created => {
        this.pullRequestBusy = false;
        if (this.activeSession?.id !== sessionId) return;
        this.replacePullRequestWorkflow(created);
        this.confirmPullRequest = false;
        this.status = 'GitHub pull request created successfully.';
        this.loadSessions();
      },
      error: error => {
        this.pullRequestBusy = false;
        if (this.activeSession?.id !== sessionId) return;
        workflow.status = 'failed';
        workflow.error = error.error?.detail || 'GitHub could not create the pull request.';
        this.http.get<any>(
          `${this.api}/api/sessions/${sessionId}/pull-requests/latest`
        ).subscribe({
          next: saved => {
            if (saved && this.activeSession?.id === sessionId) {
              this.replacePullRequestWorkflow(saved);
            }
          }
        });
      }
    });
  }

  cancelPullRequest(workflow: any): void {
    if (!this.activeSession || this.pullRequestBusy) return;
    const sessionId = this.activeSession.id;
    this.cancelScheduledDraftSave();
    this.http.post<any>(
      `${this.api}/api/sessions/${sessionId}/pull-requests/${workflow.id}/cancel`,
      {}
    ).subscribe({
      next: cancelled => {
        if (this.activeSession?.id !== sessionId) return;
        this.replacePullRequestWorkflow(cancelled);
        this.confirmPullRequest = false;
        this.status = 'Pull request draft cancelled. No branch was published.';
      },
      error: error => {
        if (this.activeSession?.id !== sessionId) return;
        workflow.error = error.error?.detail || 'Could not cancel this pull request draft.';
      }
    });
  }

  pullRequestPayload(workflow: any): any {
    return {
      selection: workflow.selection || { files: [], hunks: {} },
      title: workflow.title || '',
      body: workflow.body || '',
      draft: !!workflow.draft
    };
  }

  adjustPullRequestSelection(workflow: any): void {
    workflow.status = 'selecting';
    workflow.preview = null;
    this.confirmPullRequest = false;
    this.schedulePullRequestDraftSave(workflow);
  }

  cancelScheduledDraftSave(): void {
    if (this.selectionSaveTimer) clearTimeout(this.selectionSaveTimer);
    this.selectionSaveTimer = null;
    this.selectionSaveSequence += 1;
  }

  resetPullRequestUi(): void {
    this.cancelScheduledDraftSave();
    this.pullRequestBusy = false;
    this.confirmPullRequest = false;
  }

  replacePullRequestWorkflow(workflow: any): void {
    const index = this.pullRequestWorkflows.findIndex(item => item.id === workflow.id);
    if (index < 0) this.pullRequestWorkflows.push(workflow);
    else this.pullRequestWorkflows[index] = workflow;
    this.pullRequestWorkflows = [...this.pullRequestWorkflows];
  }

  triggerFileSelect(): void {
    if (this.uploading || !this.activeSession) return;
    this.fileInput?.nativeElement.click();
  }

  onFileSelected(event: Event): void {
    const target = event.target as HTMLInputElement;
    const selectedFile = target.files?.[0];
    if (!selectedFile || !this.activeSession) return;

    this.uploading = true;
    this.uploadingFileName = selectedFile.name;
    this.status = '';

    const data = new FormData();
    data.append('file', selectedFile);

    this.http.post<any>(`${this.api}/api/sessions/${this.activeSession.id}/documents`, data).subscribe({
      next: r => {
        this.documents.push({
          id: r.document_id || r.id,
          filename: r.filename
        });
        const chunkText = r.chunks ? ` (${r.chunks} chunks)` : '';
        this.status = `Indexed ${r.filename}${chunkText}`;
        this.uploading = false;
        this.uploadingFileName = '';
        if (this.fileInput) this.fileInput.nativeElement.value = '';
        this.loadSessions();
      },
      error: e => {
        this.status = e.error?.detail || 'File upload failed.';
        this.uploading = false;
        this.uploadingFileName = '';
        if (this.fileInput) this.fileInput.nativeElement.value = '';
      }
    });
  }

  deleteDocument(doc: SessionDocument): void {
    if (!this.activeSession || this.deletingDocIds.has(doc.id)) return;
    this.deletingDocIds.add(doc.id);

    this.http.delete(`${this.api}/api/sessions/${this.activeSession.id}/documents/${doc.id}`).subscribe({
      next: () => {
        this.documents = this.documents.filter(d => d.id !== doc.id);
        this.deletingDocIds.delete(doc.id);
        this.status = `Removed ${doc.filename} from context`;
      },
      error: e => {
        this.deletingDocIds.delete(doc.id);
        this.status = e.error?.detail || `Failed to delete ${doc.filename}`;
      }
    });
  }

  track(index: number): number {
    return index;
  }
}
